import express from "express";
import { Kafka } from "kafkajs";
import { MongoClient, MongoNetworkError, MongoOperationTimeoutError, MongoServerSelectionError } from "mongodb";
import { resolve } from "node:path";

const orderId = /^[A-Za-z0-9_-]{1,80}$/;
const topic = "wg.orders.v1";
const ordersUrl = process.env.ORDERS_URL ?? "http://127.0.0.1:18087";

interface Receipt {
  _id: string;
  projectedAt: Date;
  partition: number;
  offset: string;
}

const mongo = new MongoClient(process.env.MONGO_URL ?? "mongodb://127.0.0.1:27017", {
  serverSelectionTimeoutMS: 2000,
});
await mongo.connect();
const database = mongo.db(process.env.MONGO_DATABASE ?? "orders_ops");
const receipts = database.collection<Receipt>("receipts");
await receipts.createIndex({ projectedAt: -1, _id: -1 });

const broker = process.env.KAFKA_BROKER ?? "127.0.0.1:9092";
const consumer = new Kafka({ brokers: [broker], clientId: "orders-ops" }).consumer({
  groupId: process.env.KAFKA_GROUP ?? "wg-ops-v1",
});
let joined = false;
let stopping = false;
consumer.on(consumer.events.GROUP_JOIN, () => { joined = true; });
consumer.on(consumer.events.CRASH, () => { joined = false; });
consumer.on(consumer.events.DISCONNECT, () => { joined = false; });
await consumer.connect();
await consumer.subscribe({ topic, fromBeginning: true });
await consumer.run({
  eachMessage: async payload => {
    const { partition, message } = payload;
    const id = message.value?.toString("utf8");
    if (!id || !orderId.test(id) || message.key?.toString("utf8") !== id) {
      console.warn("Skipped invalid orders event", { partition, offset: message.offset });
      return;
    }
    // Keep the offset pending during a Mongo outage. A crash or rebalance replays it.
    while (!stopping) {
      try {
        await receipts.updateOne(
          { _id: id },
          { $setOnInsert: { projectedAt: new Date(), partition, offset: message.offset } },
          { upsert: true, timeoutMS: 3000 },
        );
        return;
      } catch (error) {
        if (!isTemporaryMongoError(error)) throw error;
        await payload.heartbeat();
      }
    }
    throw new Error("Projection interrupted before acknowledgement");
  },
});

function isTemporaryMongoError(error: unknown) {
  return error instanceof MongoNetworkError
    || error instanceof MongoServerSelectionError
    || error instanceof MongoOperationTimeoutError;
}

const app = express();
app.disable("x-powered-by");
app.get("/health", async (_req, res) => {
  try {
    await database.command({ ping: 1 });
    res.sendStatus(joined ? 200 : 503);
  } catch {
    res.sendStatus(503);
  }
});
app.get("/api/receipts", async (req, res) => {
  const id = req.query.id;
  if (id !== undefined && (typeof id !== "string" || !orderId.test(id))) {
    res.status(400).json({ error: "Invalid order ID" });
    return;
  }
  try {
    const rows = await receipts.find(id === undefined ? {} : { _id: id })
      .sort({ projectedAt: -1, _id: -1 }).limit(50).maxTimeMS(3000).toArray();
    res.set("Cache-Control", "no-store").json(rows);
  } catch {
    res.status(503).json({ error: "Receipt history is temporarily unavailable" });
  }
});
app.get("/api/orders/:id", async (req, res) => {
  const id = req.params.id;
  if (!orderId.test(id)) {
    res.status(400).json({ error: "Invalid order ID" });
    return;
  }
  res.set("Cache-Control", "no-store");
  try {
    const status = await fetch(new URL("/orders/" + id, ordersUrl), {
      signal: AbortSignal.timeout(3000),
      redirect: "error",
    });
    if (status.status === 404) {
      res.sendStatus(404);
      return;
    }
    if (!status.ok) throw new Error("Orders endpoint failed");
    const row = await status.json() as { published_at: string | null; received_at: string | null };
    res.json({ publishedAt: row.published_at, receivedAt: row.received_at });
  } catch {
    res.status(503).json({ error: "Order status is temporarily unavailable" });
  }
});
app.use(express.static(resolve("dist")));
const server = app.listen(8080, "0.0.0.0");
async function stop() {
  stopping = true;
  server.close();
  await consumer.disconnect();
  await mongo.close();
}
for (const signal of ["SIGTERM", "SIGINT"] as const) {
  process.once(signal, () => {
    stop().catch((error: unknown) => {
      console.error("Shutdown failed", error);
      process.exitCode = 1;
    });
  });
}