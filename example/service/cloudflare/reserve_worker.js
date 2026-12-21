// RULE-STOCK-001 reference consumer on Cloudflare Queues + D1: the dedup record and the conditional
// decrement commit in one D1 batch (one SQLite transaction), and the message is ACKed after the commit.
//
// Used only by scripts/inject_faults_cloudflare.py on the staging queue. A message body carries
// {run, id, quantity, faults}; faults[attempt - 1] names the fault point to trigger on that delivery.
// A fault leaves the message unACKed (retry()), so the real queue redelivers it. deliveries and acks are
// observation logs written outside the reservation transaction; they are not part of the effect.
const FAULT_POINTS = ["received", "before_commit", "after_commit"];

async function handle(db, run, id, quantity, fault) {
  if (fault === "received") return null;
  const statements = [
    db.prepare(
      `INSERT INTO reservations (run, business_id, quantity, outcome)
       SELECT ?1, ?2, ?3, CASE WHEN stock >= ?3 THEN 'pending' ELSE 'rejected' END FROM inventory WHERE run = ?1
       ON CONFLICT DO NOTHING`).bind(run, id, quantity),
    db.prepare(
      `UPDATE inventory SET stock = stock - ?3 WHERE run = ?1 AND stock >= ?3
       AND EXISTS (SELECT 1 FROM reservations WHERE run = ?1 AND business_id = ?2 AND outcome = 'pending')`)
      .bind(run, id, quantity),
    db.prepare(`UPDATE reservations SET outcome = 'accepted' WHERE run = ?1 AND business_id = ?2 AND outcome = 'pending'`)
      .bind(run, id),
    db.prepare(`SELECT outcome FROM reservations WHERE run = ?1 AND business_id = ?2`).bind(run, id),
  ];
  // A failing last statement makes D1 roll back the whole batch: the transaction never commits.
  if (fault === "before_commit") statements.push(db.prepare(`INSERT INTO fault_abort (x) VALUES (NULL)`));
  let results;
  try {
    results = await db.batch(statements);
  } catch (error) {
    if (fault === "before_commit") return null;
    throw error;
  }
  const result = { outcome: results[3].results[0].outcome, duplicate: results[0].meta.changes === 0 };
  return fault === "after_commit" ? null : result;
}

export default {
  async queue(batch, env) {
    for (const message of batch.messages) {
      const { run, id, quantity, faults = [] } = message.body ?? {};
      if (typeof run !== "string" || typeof id !== "string" || !Number.isInteger(quantity)) {
        message.ack(); // not a reservation of this harness
        continue;
      }
      const fault = FAULT_POINTS.includes(faults[message.attempts - 1]) ? faults[message.attempts - 1] : null;
      const at = Date.now();
      const result = await handle(env.DB, run, id, quantity, fault);
      // handle returns null only when the fault fired; a planned point the path never reaches is not logged.
      await env.DB.prepare(`INSERT INTO deliveries (run, business_id, attempt, fault, at) VALUES (?1, ?2, ?3, ?4, ?5)`)
        .bind(run, id, message.attempts, result === null ? fault : null, at).run();
      if (result === null) {
        message.retry();
        continue;
      }
      message.ack();
      await env.DB.prepare(`INSERT INTO acks (run, business_id, attempt, outcome, duplicate) VALUES (?1, ?2, ?3, ?4, ?5)`)
        .bind(run, id, message.attempts, result.outcome, result.duplicate ? 1 : 0).run();
    }
  },
};
