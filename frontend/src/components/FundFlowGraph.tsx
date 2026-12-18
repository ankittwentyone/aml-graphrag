import cytoscape from "cytoscape";
import { useEffect, useRef } from "react";

type Props = {
  elements: cytoscape.ElementDefinition[];
  selectedTxId: string | null;
  onSelectTx: (txId: string) => void;
};

export function FundFlowGraph({ elements, selectedTxId, onSelectTx }: Props) {
  const host = useRef<HTMLDivElement>(null);
  const graph = useRef<cytoscape.Core | null>(null);

  useEffect(() => {
    const node = host.current;
    if (!node || elements.length === 0) {
      return;
    }
    const cy = cytoscape({
      container: node,
      elements,
      layout: { name: "breadthfirst", directed: true, padding: 16 },
      style: [
        {
          selector: "node",
          style: {
            label: "data(label)",
            "font-size": 10,
            "background-color": "#3f5c52",
            color: "#f4f7f5",
            "text-valign": "center",
            "text-halign": "center",
            width: 78,
            height: 28,
          },
        },
        {
          selector: "node.seed",
          style: { "background-color": "#8a3b12" },
        },
        {
          selector: "edge",
          style: {
            width: 1.5,
            label: "data(amount)",
            "font-size": 8,
            color: "#3f4a45",
            "line-color": "#8aa396",
            "target-arrow-shape": "triangle",
            "target-arrow-color": "#8aa396",
            "curve-style": "bezier",
          },
        },
        {
          selector: "edge.cycle",
          style: { width: 3, "line-color": "#9b2c2c", "target-arrow-color": "#9b2c2c" },
        },
        {
          selector: "edge.selected",
          style: { width: 4, "line-color": "#1d4ed8", "target-arrow-color": "#1d4ed8" },
        },
      ],
    });
    cy.on("tap", "edge", (event) => {
      onSelectTx(String(event.target.id()));
    });
    graph.current = cy;
    return () => {
      cy.destroy();
      graph.current = null;
    };
  }, [elements, onSelectTx]);

  useEffect(() => {
    const cy = graph.current;
    if (!cy || !selectedTxId) {
      return;
    }
    cy.edges().removeClass("selected");
    const edge = cy.getElementById(selectedTxId);
    if (edge.nonempty()) {
      edge.addClass("selected");
      cy.animate({ fit: { eles: edge.closedNeighborhood(), padding: 40 }, duration: 200 });
    }
  }, [selectedTxId, elements]);

  if (elements.length === 0) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-stone-500">
        Fund-flow graph appears when an investigation returns a subgraph.
      </div>
    );
  }

  return <div ref={host} className="h-full w-full" />;
}
