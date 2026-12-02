"use client";

import { useEffect, useId, useRef, useState } from "react";
import * as d3 from "d3";
import { fetchApi } from "../lib/api";

type CoPurchaseNode = {
  id: string;
  label: string;
  degree_weight: number;
};

type CoPurchasePair = {
  source_id: string;
  source_label: string;
  target_id: string;
  target_label: string;
  order_count: number;
};

type CoPurchaseResponse = {
  available: boolean;
  source: string;
  freshness: string | null;
  reason: string | null;
  nodes: CoPurchaseNode[];
  pairs: CoPurchasePair[];
};

type SimNode = d3.SimulationNodeDatum & CoPurchaseNode;
type SimLink = d3.SimulationLinkDatum<SimNode> & { order_count: number };

export function CoPurchaseGraph({ refreshTrigger = 0 }: { refreshTrigger?: number }) {
  const [minCount, setMinCount] = useState(1);
  const [data, setData] = useState<CoPurchaseResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const svgRef = useRef<SVGSVGElement | null>(null);
  const minCountInputId = useId();
  const tableCaptionId = useId();

  useEffect(() => {
    let active = true;
    async function load() {
      setLoading(true);
      setError(null);
      try {
        const res = await fetchApi<CoPurchaseResponse>(
          `/api/v1/customer-genome/co-purchases?min_count=${minCount}`,
        );
        if (active) setData(res);
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "Unable to load co-purchases.");
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [minCount, refreshTrigger]);

  useEffect(() => {
    const svgEl = svgRef.current;
    if (!svgEl || !data || !data.available || data.pairs.length === 0) {
      if (svgEl) d3.select(svgEl).selectAll("*").remove();
      return;
    }

    const width = 640;
    const height = 300;
    const svg = d3.select(svgEl);
    svg.selectAll("*").remove();

    const nodes: SimNode[] = data.nodes.map((n) => ({ ...n }));
    const nodeById = new Map(nodes.map((n) => [n.id, n]));
    const links: SimLink[] = data.pairs
      .filter((p) => nodeById.has(p.source_id) && nodeById.has(p.target_id))
      .map((p) => ({
        source: p.source_id,
        target: p.target_id,
        order_count: p.order_count,
      }));

    const simulation = d3
      .forceSimulation<SimNode>(nodes)
      .force(
        "link",
        d3
          .forceLink<SimNode, SimLink>(links)
          .id((d) => d.id)
          .distance(100),
      )
      .force("charge", d3.forceManyBody().strength(-220))
      .force("center", d3.forceCenter(width / 2, height / 2))
      .force("collide", d3.forceCollide<SimNode>(28));

    const linkSelection = svg
      .append("g")
      .attr("stroke", "#868685")
      .attr("stroke-opacity", 0.7)
      .selectAll("line")
      .data(links)
      .join("line")
      .attr("stroke-width", (d) => Math.min(8, 1 + d.order_count));

    const nodeSelection = svg
      .append("g")
      .selectAll("g")
      .data(nodes)
      .join("g");

    nodeSelection
      .append("circle")
      .attr("r", (d) => Math.min(24, 10 + d.degree_weight * 2))
      .attr("fill", "#9fe870")
      .attr("stroke", "#0e0f0c")
      .attr("stroke-width", 1.5);

    nodeSelection
      .append("text")
      .text((d) => d.label)
      .attr("x", 14)
      .attr("y", 4)
      .attr("font-size", "12px")
      .attr("fill", "#0e0f0c");

    simulation.on("tick", () => {
      linkSelection
        .attr("x1", (d) => (d.source as SimNode).x ?? 0)
        .attr("y1", (d) => (d.source as SimNode).y ?? 0)
        .attr("x2", (d) => (d.target as SimNode).x ?? 0)
        .attr("y2", (d) => (d.target as SimNode).y ?? 0);

      nodeSelection.attr("transform", (d) => {
        const cx = Math.max(20, Math.min(width - 80, d.x ?? width / 2));
        const cy = Math.max(20, Math.min(height - 20, d.y ?? height / 2));
        return `translate(${cx}, ${cy})`;
      });
    });

    return () => {
      simulation.stop();
    };
  }, [data]);

  return (
    <section className="data-card cg-copurchase" aria-labelledby="copurchase-title">
      <div className="card-header">
        <div>
          <h2 id="copurchase-title">Repeat-buyer co-purchases</h2>
          <p className="muted">
            Product variants bought together by repeat buyers across qualifying orders.
            {data?.source ? ` Source: ${data.source}.` : ""}
          </p>
        </div>
        <div className="cg-filter-inline">
          <label htmlFor={minCountInputId}>Minimum shared orders</label>
          <input
            id={minCountInputId}
            type="number"
            min={1}
            max={100}
            value={minCount}
            onChange={(e) => setMinCount(Math.max(1, Number(e.target.value) || 1))}
          />
        </div>
      </div>

      {loading && <p className="muted">Loading co-purchase graph…</p>}
      {error && (
        <div role="alert" className="state-card error">
          {error}
        </div>
      )}
      {data && !data.available && (
        <p className="muted">
          Co-purchase projection unavailable ({data.reason ?? "unavailable"}).
        </p>
      )}
      {data && data.available && data.pairs.length === 0 && (
        <p className="muted">No co-purchased variant pairs meet the minimum count yet.</p>
      )}

      {data && data.available && data.pairs.length > 0 && (
        <>
          <figure className="cg-graph-figure">
            <svg
              ref={svgRef}
              className="cg-graph-svg"
              viewBox="0 0 640 300"
              role="img"
              aria-label="Co-purchase network of product variants bought together by repeat buyers"
            />
            <figcaption className="muted">
              Showing {data.pairs.length} variant pairs (minimum {minCount} qualifying orders).
            </figcaption>
          </figure>
          <div tabIndex={0} role="region" aria-labelledby={tableCaptionId} className="table-wrap">
            <table>
              <caption id={tableCaptionId}>Repeat-buyer co-purchase pairs</caption>
              <thead>
                <tr>
                  <th scope="col">Variant A</th>
                  <th scope="col">Variant B</th>
                  <th scope="col">Shared qualifying orders</th>
                </tr>
              </thead>
              <tbody>
                {data.pairs.map((pair) => (
                  <tr key={`${pair.source_id}-${pair.target_id}`}>
                    <th scope="row">{pair.source_label}</th>
                    <td>{pair.target_label}</td>
                    <td>{pair.order_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}
