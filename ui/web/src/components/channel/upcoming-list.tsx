import type { components } from "@/lib/api-types";
import { SectionHeading, MonoTimestamp, StatusPill } from "@/components/primitives";

type CalendarEntryResp = components["schemas"]["CalendarEntryResp"];

export function UpcomingList({ entries }: { entries: CalendarEntryResp[] }) {
  if (entries.length === 0) {
    return (
      <div>
        <SectionHeading>Upcoming</SectionHeading>
        <p className="mt-6 font-display italic text-paper-muted text-sm">
          Nothing on the schedule yet.
        </p>
      </div>
    );
  }

  return (
    <div>
      <SectionHeading count={entries.length}>Upcoming</SectionHeading>
      <div className="mt-6">
        <div className="grid grid-cols-[auto_1fr_auto] gap-x-6 font-mono text-[11px] tracking-wider uppercase text-paper-muted pb-2 border-b border-rule">
          <span>Scheduled</span>
          <span>Topic</span>
          <span className="text-right">Status</span>
        </div>
        <ul>
          {entries.map((e, i) => {
            const unix = Math.floor(new Date(e.scheduled_at).getTime() / 1000);
            return (
              <li
                key={`${e.scheduled_at}-${i}`}
                className="grid grid-cols-[auto_1fr_auto] gap-x-6 py-3 border-b border-rule/40 items-baseline"
              >
                <MonoTimestamp unix={unix} format="date" className="text-xs" />
                <span className="font-body text-sm text-paper truncate">
                  {e.topic}
                </span>
                <span className="text-right">
                  <StatusPill status={e.status ?? "planned"} />
                </span>
              </li>
            );
          })}
        </ul>
      </div>
    </div>
  );
}
