import { useState } from "react";
import { api, auth } from "../api/client";
import { Button, Notice } from "../components/ui";

/** Token API (X-API-Token) – chroni przed żądaniami z obcych stron otwartych w tej samej przeglądarce. */
export function Login({ onDone }: { onDone: () => void }) {
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    const token = value.trim();
    if (!token) return;
    setBusy(true);
    try {
      await api.verifyToken(token);
      auth.set(token);
      onDone();
    } catch (e) {
      setError(e instanceof Error && "status" in e && (e as { status: number }).status === 401 ? "Ten token nie pasuje do serwera." : String((e as Error).message ?? e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="mx-auto flex min-h-dvh max-w-md flex-col justify-center px-6">
      <p className="font-marker text-3xl text-marker">PhotoAI</p>
      <h1 className="mt-2 text-3xl font-bold font-stretch-[108%]">Wpisz token dostępu</h1>
      <p className="mt-3 text-ink-soft">
        Token jest w pliku <span className="font-semibold text-ink">data/api_token</span> na serwerze albo w zmiennej{" "}
        <span className="font-semibold text-ink">PHOTOAI_API_TOKEN</span> w pliku .env. Przeglądarka zapamięta go na tym komputerze.
      </p>
      <form
        className="mt-6 space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <label className="block text-sm font-semibold" htmlFor="token">
          Token
        </label>
        <input
          id="token"
          type="password"
          autoComplete="current-password"
          autoFocus
          value={value}
          onChange={(e) => setValue(e.target.value)}
          className="w-full rounded-[4px] border border-line bg-white px-3 py-2"
        />
        {error && <Notice tone="error">{error}</Notice>}
        <Button type="submit" variant="primary" disabled={busy || !value.trim()}>
          {busy ? "Sprawdzam…" : "Wejdź"}
        </Button>
      </form>
    </main>
  );
}
