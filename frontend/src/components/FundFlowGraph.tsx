import cytoscape from "cytoscape";
import { useEffect, useRef } from "react";

type Props = {
  elements: cytoscape.ElementDefinition[];
};

export function FundFlowGraph({ elements }: Props) {
  const host = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const node = host.current;
    if (!node || elements.length === 0) {
      return;
    }
    const cy = cytoscape({
      container: node,
      elements,
      layout: { name: "breadthfirst", directed: true },
      style: [
        {
          selector: "node",
          style: {
            label: "data(label)",
            "font-size": 11,
            "background-color": "#1f4b3a",
            color: "#f4f7f5",
            "text-valign": "center",
            "text-halign": "center",
            width: 72,
            height: 28,
          },
        },
        {
          selector: "edge",
          style: {
            width: 1.5,
            "line-color": "#8aa396",
            "target-arrow-shape": "triangle",
            "target-arrow-color": "#8aa396",
            "curve-style": "bezier",
          },
        },
      ],
    });
    return () => {
      cy.destroy();
    };
  }, [elements]);

  if (elements.length === 0) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-stone-500">
        Fund-flow graph appears when an investigation returns a subgraph.
      </div>
    );
  }

  return <div ref={host} className="h-full w-full" />;
}
