import type { CostLine as CostLineT } from "@/lib/api";
import { SectionHeading, CostLine, Hairline } from "@/components/primitives";

export function CostPanel({ costs, total }: { costs: CostLineT[]; total: number }) {
  // Sum by provider
  const byProvider = new Map<string, number>();
  for (const c of costs) {
    byProvider.set(c.provider, (byProvider.get(c.provider) ?? 0) + c.cost_usd);
  }
  const providers = [...byProvider.entries()].sort((a, b) => b[1] - a[1]);

  return (
    <div>
      <SectionHeading>Costs</SectionHeading>
      <div className="mt-4 space-y-1">
        {providers.length === 0 ? (
          <p className="font-mono text-xs text-paper-muted italic">no costs recorded yet</p>
        ) : (
          <>
            {providers.map(([provider, amt]) => (
              <CostLine key={provider} label={provider} amount={amt} />
            ))}
            <Hairline className="!my-2 opacity-40" />
            <CostLine label="total" amount={total} emphasis />
          </>
        )}
      </div>
    </div>
  );
}
