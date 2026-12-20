import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./style.css";

interface Receipt {
  _id: string;
  projectedAt: string;
  partition: number;
  offset: string;
}

type OrderStatus = { publishedAt: string | null; receivedAt: string | null };

function Console() {
  const [order, setOrder] = useState<OrderStatus | "unavailable" | null>(null);
  const [query, setQuery] = useState("");
  const [view, setView] = useState({ id: "" });
  const [rows, setRows] = useState<Receipt[]>([]);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");

  useEffect(() => {
    const request = new AbortController();
    const params = view.id ? "?" + new URLSearchParams({ id: view.id }).toString() : "";
    void (async () => {
      try {
        const [response, orderResponse] = await Promise.all([
          fetch("/api/receipts" + params, { signal: request.signal }),
          view.id ? fetch("/api/orders/" + encodeURIComponent(view.id), { signal: request.signal }) : undefined,
        ]);
        const details = orderResponse?.ok
          ? await orderResponse.json() as OrderStatus
          : orderResponse && orderResponse.status !== 404 ? "unavailable" : null;
        if (!response.ok) throw new Error("Receipt lookup failed");
        const data = await response.json() as Receipt[];
        if (!request.signal.aborted) {
          setRows(data);
          setOrder(details);
          setStatus("ready");
        }
      } catch {
        if (!request.signal.aborted) setStatus("error");
      }
    })();
    return () => request.abort();
  }, [view]);

  function load(id: string) {
    setStatus("loading");
    setView({ id });
  }

  return (
    <main>
      <header><span>WEBHOOK GUARD / ORDERS</span><h1>Receipt history</h1></header>
      <form onSubmit={event => { event.preventDefault(); load(query.trim()); }}>
        <label htmlFor="order">Order ID</label>
        <div className="controls">
          <input id="order" placeholder="Search by exact ID" pattern="[A-Za-z0-9_\-]{1,80}"
            maxLength={80} value={query} onChange={event => setQuery(event.target.value)} />
          <button type="submit">Search</button>
          <button type="button" className="secondary" onClick={() => load(view.id)}>Refresh</button>
          {view.id && <button type="button" className="secondary" onClick={() => {
            setQuery("");
            load("");
          }}>Clear</button>}
        </div>
      </form>
      {status === "ready" && view.id && order === "unavailable" &&
        <p role="status">The source order status is temporarily unavailable.</p>}
      {status === "ready" && order && order !== "unavailable" &&
        <p role="status">
          Source status: {order.receivedAt ? "Received" : order.publishedAt ? "Published, awaiting receipt" : "Queued for Kafka"}.
        </p>}
      <section aria-label="Projected receipts" aria-busy={status === "loading"}>
        {status === "loading" && <p role="status">Loading receipts…</p>}
        {status === "error" && <p role="alert">Receipt history is unavailable. Try Refresh.</p>}
        {status === "ready" && rows.length === 0 && <p role="status">No projected receipts found.</p>}
        {status === "ready" && rows.length > 0 &&
          <table>
            <caption>{view.id ? "Matching receipt" : "Latest 50 receipts"}</caption>
            <thead><tr><th scope="col">Order</th><th scope="col">Projected</th><th scope="col">Partition</th><th scope="col">Offset</th></tr></thead>
            <tbody>{rows.map(row => <tr key={row._id}>
              <th scope="row">{row._id}</th>
              <td><time dateTime={row.projectedAt}>{new Date(row.projectedAt).toLocaleString()}</time></td>
              <td>{row.partition}</td><td>{row.offset}</td>
            </tr>)}</tbody>
          </table>}
      </section>
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<Console />);