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

    const width = 800;
    const height = 420;
    const padX = 115;
    const padTop = 48;
    const padBottom = 64;
    const radiusOf = (d: SimNode) => Math.min(24, 10 + d.degree_weight * 2);
    const shortLabel = (label: string) =>
      label.length > 26 ? `${label.slice(0, 25).trimEnd()}…` : label;
    const clampPos = (d: SimNode) => ({
      x: Math.max(padX, Math.min(width - padX, d.x ?? width / 2)),
      y: Math.max(padTop, Math.min(height - padBottom, d.y ?? height / 2)),
    });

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
          .distance(190),
      )
      .force("charge", d3.forceManyBody().strength(-520))
      .force("x", d3.forceX<SimNode>(width / 2).strength(0.06))
      .force("y", d3.forceY<SimNode>(height / 2).strength(0.08))
      .force("center", d3.forceCenter(width / 2, height / 2))
      .force("collide", d3.forceCollide<SimNode>((d) => radiusOf(d) + 64));

    const linkSelection = svg
      .append("g")
      .attr("stroke", "var(--line)")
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

    nodeSelection.append("title").text((d) => d.label);

    nodeSelection
      .append("circle")
      .attr("r", radiusOf)
      .attr("fill", "var(--brand)")
      .attr("stroke", "var(--ink)")
      .attr("stroke-width", 1.5);

    nodeSelection
      .append("text")
      .text((d) => shortLabel(d.label))
      .attr("x", 0)
      .attr("y", (d) => radiusOf(d) + 18)
      .attr("text-anchor", "middle")
      .attr("font-size", "12px")
      .attr("font-weight", "600")
      .attr("fill", "var(--ink)")
      .attr("paint-order", "stroke")
      .attr("stroke", "var(--surface-subtle)")
      .attr("stroke-width", 4)
      .attr("stroke-linejoin", "round");

    simulation.on("tick", () => {
      linkSelection
        .attr("x1", (d) => clampPos(d.source as SimNode).x)
        .attr("y1", (d) => clampPos(d.source as SimNode).y)
        .attr("x2", (d) => clampPos(d.target as SimNode).x)
        .attr("y2", (d) => clampPos(d.target as SimNode).y);

      nodeSelection.attr("transform", (d) => {
        const { x, y } = clampPos(d);
        return `translate(${x}, ${y})`;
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
              viewBox="0 0 800 420"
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
