import { api } from "@/lib/api";
import { Header } from "@/components/dashboard/header";
import { OnAirList } from "@/components/dashboard/on-air-list";
import { AwaitingList } from "@/components/dashboard/awaiting-list";
import { ScheduledGrid } from "@/components/dashboard/scheduled-grid";
import { MonthRollupStrip } from "@/components/dashboard/month-rollup";
import { Hairline } from "@/components/primitives";

export const dynamic = "force-dynamic"; // always fresh; no caching of dashboard

export default async function Home() {
  const { data, error } = await api.GET("/api/dashboard");

  if (error || !data) {
    return (
      <main className="max-w-5xl mx-auto px-8 py-16">
        <Header />
        <Hairline className="my-8" />
        <p className="font-display italic text-paper-muted text-center py-20">
          Could not reach the API. Is the FastAPI server running on :8000?
        </p>
      </main>
    );
  }

  const onAir = data.channels.filter((c) => c.current_run && c.current_run.status === "running");
  const awaiting = data.channels.filter((c) => c.awaiting_gate !== null && c.awaiting_gate !== undefined);

  return (
    <main className="max-w-5xl mx-auto px-8 py-10">
      <Header />
      <Hairline className="my-8" />

      <section className="mb-12">
        <OnAirList cards={onAir} />
      </section>

      {awaiting.length > 0 && (
        <section className="mb-12">
          <AwaitingList cards={awaiting} />
        </section>
      )}

      <section className="mb-12">
        <ScheduledGrid cards={data.channels} />
      </section>

      <Hairline className="my-10" />

      <section>
        <MonthRollupStrip rollup={data.month_rollup} />
      </section>
    </main>
  );
}
