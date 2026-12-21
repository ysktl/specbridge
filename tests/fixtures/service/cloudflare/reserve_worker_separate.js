// Mutant of example/service/cloudflare/reserve_worker.js: the dedup record is written in its own D1 call
// after the stock decrement has committed (dedup=separate). The staging fault injection must report a
// double effect for this worker.
const FAULT_POINTS = ["received", "after_stock_commit", "after_commit"];

async function handle(db, run, id, quantity, fault) {
  if (fault === "received") return null;
  const seen = await db.prepare(`SELECT outcome FROM reservations WHERE run = ?1 AND business_id = ?2`).bind(run, id).first();
  if (seen) return { outcome: seen.outcome, duplicate: true };
  const updated = await db.prepare(`UPDATE inventory SET stock = stock - ?2 WHERE run = ?1 AND stock >= ?2`)
    .bind(run, quantity).run();
  if (fault === "after_stock_commit") return null;
  const outcome = updated.meta.changes ? "accepted" : "rejected";
  await db.prepare(`INSERT INTO reservations (run, business_id, quantity, outcome) VALUES (?1, ?2, ?3, ?4)`)
    .bind(run, id, quantity, outcome).run();
  return fault === "after_commit" ? null : { outcome, duplicate: false };
}

export default {
  async queue(batch, env) {
    for (const message of batch.messages) {
      const { run, id, quantity, faults = [] } = message.body ?? {};
      if (typeof run !== "string" || typeof id !== "string" || !Number.isInteger(quantity)) {
        message.ack();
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
