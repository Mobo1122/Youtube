export default function Loading() {
  return (
    <main className="max-w-5xl mx-auto px-8 py-10">
      <div className="flex items-baseline justify-between animate-pulse">
        <div className="h-8 w-64 bg-ink-raised" />
        <div className="h-4 w-32 bg-ink-raised" />
      </div>
      <hr className="my-8 border-rule" />
      <div className="space-y-8 animate-pulse">
        {[0, 1, 2].map((i) => (
          <div key={i}>
            <div className="h-3 w-24 bg-ink-raised" />
            <div className="mt-3 h-16 bg-ink-raised" />
          </div>
        ))}
      </div>
    </main>
  );
}
