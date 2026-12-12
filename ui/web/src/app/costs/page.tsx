import Link from "next/link";
import { api } from "@/lib/api";
import { displayNameOf, getChannelDisplayMap } from "@/lib/channels";
import { CostLine, Hairline, SectionHeading } from "@/components/primitives";

export const dynamic = "force-dynamic";

export default async function CostsPage({
  searchParams,
}: {
  searchParams: Promise<{ month?: string }>;
}) {
  const { month } = await searchParams;
  const [{ data, error }, displayNames] = await Promise.all([
    api.GET("/api/costs/summary", { params: { query: { month } } }),
    getChannelDisplayMap(),
  ]);

  // Build list of the last 6 months for the month selector
  const now = new Date();
  const months: string[] = [];
  for (let i = 0; i < 6; i++) {
    const d = new Date(now.getUTCFullYear(), now.getUTCMonth() - i, 1);
    months.push(
      `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`,
    );
  }
  const activeMonth = month ?? months[0];

  return (
    <main className="max-w-4xl mx-auto px-8 py-10">
      <nav className="font-mono text-xs text-paper-muted">
        <Link href="/" className="hover:text-ember transition-colors">
          ← home
        </Link>
      </nav>

      <h1
        className="mt-6 font-display text-5xl text-paper"
        style={{ fontVariationSettings: '"SOFT" 30, "WONK" 1, "opsz" 72' }}
      >
        Ledger
      </h1>

      <div className="mt-4 flex gap-3 font-mono text-xs uppercase tracking-[0.2em]">
        {months.map((m) => (
          <Link
            key={m}
            href={m === months[0] ? "/costs" : `/costs?month=${m}`}
            className={
              m === activeMonth
                ? "text-ember border-b border-ember pb-1"
                : "text-paper-muted hover:text-ember border-b border-transparent pb-1"
            }
          >
            {m}
          </Link>
        ))}
      </div>

      <Hairline className="my-8" />

      {error && (
        <p className="font-mono text-xs text-crimson">
          could not load cost summary
        </p>
      )}

      {data && (
        <>
          <div className="mb-10 font-display text-3xl tabular-nums">
            <span className="text-paper">${data.total_usd.toFixed(2)}</span>
            <span className="text-paper-muted text-sm ml-3 uppercase tracking-[0.2em]">
              total · {data.month}
            </span>
          </div>

          <div className="grid md:grid-cols-2 gap-10">
            <section>
              <SectionHeading>By Channel</SectionHeading>
              <div className="mt-4 space-y-1">
                {data.rows.length === 0 && (
                  <p className="font-display italic text-paper-muted text-sm">
                    No spend recorded this month.
                  </p>
                )}
                {data.rows.map((row) => (
                  <div
                    key={row.channel}
                    className="flex justify-between font-mono text-sm tabular-nums border-b border-rule/40 pb-1"
                  >
                    <Link
                      href={`/channel/${row.channel}`}
                      className="text-paper hover:text-ember transition-colors"
                    >
                      {displayNameOf(displayNames, row.channel)}
                    </Link>
                    <span className="text-paper-muted">
                      <span className="mr-4 opacity-60">{row.runs} runs</span>
                      <span className="text-paper">
                        ${row.total_usd.toFixed(2)}
                      </span>
                    </span>
                  </div>
                ))}
              </div>
            </section>

            <section>
              <SectionHeading>By Provider</SectionHeading>
              <div className="mt-4 space-y-1">
                {Object.keys(data.by_provider).length === 0 && (
                  <p className="font-display italic text-paper-muted text-sm">
                    —
                  </p>
                )}
                {Object.entries(data.by_provider).map(([provider, amount]) => (
                  <CostLine
                    key={provider}
                    label={provider}
                    amount={amount as number}
                  />
                ))}
              </div>
            </section>
          </div>
        </>
      )}
    </main>
  );
}
