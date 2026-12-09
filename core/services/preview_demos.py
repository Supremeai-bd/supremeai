"""Built-in Live Preview demos — a real, runnable gallery with zero setup.

বাংলা মন্তব্য
==============
ইউজার "কোড দাও" বললে আগে শুধু ফাইল-লিস্ট পেত। এখন ``/api/v1/preview/demo/<slug>``
হিট করলেই একটি সত্যিকারের চলমান অ্যাপ খুলে যায় (স্টুডিও-সহ)। এটি:

* auth ছাড়াই কাজ করে (read-only, কোনো ইউজার-ডেটা নেই) — তাই "প্রিভিউ কেমন
  দেখায়" প্রশ্নের উত্তর একটা লিঙ্ক;
* CDN/API-key ছাড়াই চলে — আবহাওয়ার ডেমো Open-Meteo (কী-লাগে-না, CORS-ওপেন);
* আজকের বাস্তব ফাঁকটাই দেখায়: "weather" → কোড + প্রিভিউ — দুটোই;
* চ্যাট মডেল এই slug-গুলো উল্লেখ করতে পারে (``/api/v1/preview/demo/weather``)।

Slug তালিকা বাড়াতে শুধু ``DEMOS``-এ একটি এন্ট্রি যোগ করলেই হবে।
"""

from __future__ import annotations

from dataclasses import dataclass

from core.services.live_preview import PreviewFile, build_preview


@dataclass(frozen=True)
class DemoProject:
    slug: str
    title: str
    summary: str
    files: tuple[tuple[str, str], ...]


_INDEX = (
    "<!DOCTYPE html>\n"
    '<html lang="en">\n<head><meta charset="utf-8" />'
    "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\" />"
    "<title>__TITLE__</title></head>\n"
    '<body><div id="root"></div></body>\n</html>\n'
).replace("__TITLE__", "SupremeAI Live Preview")


_WEATHER_APP = '''import { useEffect, useRef, useState } from 'react';

/* বাংলা: শহর-সার্চ Open-Meteo geocoding (কী-লাগে-না, CORS-ওপেন) → খোঁজার
   সাথে সাথে সাজেশন; বেছে নিলে ৫-দিনের পূর্বাভাস। সব UI লেখা বাংলায়। */

type Place = { id: number; name: string; admin1?: string; country: string; lat: number; lon: number };

const QUICK: { name: string; lat: number; lon: number; region: string }[] = [
  { name: 'ঢাকা', lat: 23.8103, lon: 90.4125, region: 'বাংলাদেশ' },
  { name: 'চট্টগ্রাম', lat: 22.3569, lon: 91.7832, region: 'বাংলাদেশ' },
  { name: 'সিলেট', lat: 24.8949, lon: 91.8687, region: 'বাংলাদেশ' },
  { name: 'লন্ডন', lat: 51.5072, lon: -0.1276, region: 'যুক্তরাজ্য' },
  { name: 'টোকিও', lat: 35.6762, lon: 139.6503, region: 'জাপান' },
];

const WEATHER_CODES: Record<number, { label: string; icon: string }> = {
  0: { label: 'পরিষ্কার আকাশ', icon: '☀️' },
  1: { label: 'প্রায় পরিষ্কার', icon: '🌤️' },
  2: { label: 'আংশিক মেঘলা', icon: '⛅' },
  3: { label: 'মেঘে ঢাকা', icon: '☁️' },
  45: { label: 'কুয়াশা', icon: '🌫️' },
  48: { label: 'ঘন কুয়াশা', icon: '🌫️' },
  51: { label: 'হালকা গুঁড়ি বৃষ্টি', icon: '🌦️' },
  53: { label: 'গুঁড়ি বৃষ্টি', icon: '🌦️' },
  61: { label: 'বৃষ্টি', icon: '🌧️' },
  63: { label: 'মাঝারি বৃষ্টি', icon: '🌧️' },
  65: { label: 'ভারী বৃষ্টি', icon: '⛈️' },
  71: { label: 'তুষারপাত', icon: '🌨️' },
  80: { label: 'বৃষ্টির ঝাপটা', icon: '🌦️' },
  95: { label: 'বজ্রঝড়', icon: '⛈️' },
  96: { label: 'বজ্রঝড় ও শিলা', icon: '⛈️' },
};

const DAYS = ['রবি', 'সোম', 'মঙ্গল', 'বুধ', 'বৃহঃ', 'শুক্র', 'শনি'];

type Current = {
  temperature_2m: number;
  relative_humidity_2m: number;
  apparent_temperature: number;
  wind_speed_10m: number;
  weather_code: number;
  is_day: number;
};

type Daily = {
  time: string[];
  temperature_2m_max: number[];
  temperature_2m_min: number[];
  weather_code: number[];
};

function gradientFor(code: number, isDay: number): string {
  if (!isDay) return 'from-indigo-950 via-slate-900 to-slate-950';
  if ([0, 1].includes(code)) return 'from-sky-500 via-sky-700 to-slate-900';
  if ([2, 3, 45, 48].includes(code)) return 'from-slate-500 via-slate-700 to-slate-900';
  return 'from-slate-700 via-slate-800 to-slate-950';
}

export default function App() {
  const [place, setPlace] = useState(QUICK[0]);
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<Place[]>([]);
  const [open, setOpen] = useState(false);
  const [searching, setSearching] = useState(false);
  const [current, setCurrent] = useState<Current | null>(null);
  const [daily, setDaily] = useState<Daily | null>(null);
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  const [error, setError] = useState('');
  const [tick, setTick] = useState(0);
  const boxRef = useRef<HTMLDivElement | null>(null);

  // শহর-সার্চ: ৩৫০ms debounce, ছোট কোয়েরিতে চুপচাপ অপেক্ষা
  useEffect(() => {
    const q = query.trim();
    if (q.length < 2) {
      setResults([]);
      setSearching(false);
      return;
    }
    setSearching(true);
    let alive = true;
    const timer = setTimeout(() => {
      fetch(
        'https://geocoding-api.open-meteo.com/v1/search?count=6&language=bn&format=json&name=' +
          encodeURIComponent(q)
      )
        .then((r) => r.json())
        .then((j) => {
          if (!alive) return;
          setResults(Array.isArray(j.results) ? j.results : []);
          setSearching(false);
        })
        .catch(() => {
          if (!alive) return;
          setResults([]);
          setSearching(false);
        });
    }, 350);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [query]);

  // বাইরে ক্লিক করলে সাজেশন-তালিকা বন্ধ
  useEffect(() => {
    function onDoc(e: MouseEvent) {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false);
    }
    document.addEventListener('mousedown', onDoc);
    return () => document.removeEventListener('mousedown', onDoc);
  }, []);

  // আবহাওয়া — বেছে নেওয়া শহর বদলালে (বা রিট্রাই চাপলে) আবার
  useEffect(() => {
    let alive = true;
    setStatus('loading');
    setError('');
    const url =
      'https://api.open-meteo.com/v1/forecast?latitude=' +
      place.lat +
      '&longitude=' +
      place.lon +
      '&current=temperature_2m,relative_humidity_2m,apparent_temperature,wind_speed_10m,weather_code,is_day' +
      '&daily=temperature_2m_max,temperature_2m_min,weather_code' +
      '&timezone=auto&forecast_days=5';
    fetch(url)
      .then((r) => {
        if (!r.ok) throw new Error('আবহাওয়া সার্ভিস ' + r.status + ' ফিরিয়েছে');
        return r.json();
      })
      .then((j) => {
        if (!alive) return;
        setCurrent(j.current);
        setDaily(j.daily);
        setStatus('ready');
      })
      .catch((e: Error) => {
        if (!alive) return;
        setError(e.message);
        setStatus('error');
      });
    return () => {
      alive = false;
    };
  }, [place.lat, place.lon, tick]);

  function pick(p: { name: string; lat: number; lon: number; region?: string; admin1?: string; country?: string }) {
    setPlace({ name: p.name, lat: p.lat, lon: p.lon, region: p.region || p.admin1 || p.country || '' });
    setQuery('');
    setResults([]);
    setOpen(false);
  }

  const code = current ? current.weather_code : 0;
  const meta = WEATHER_CODES[code] || { label: 'আবহাওয়া', icon: '🌡️' };
  const gradient = gradientFor(code, current ? current.is_day : 1);

  return (
    <main className={'min-h-screen bg-gradient-to-br ' + gradient + ' text-white transition-colors duration-500'}>
      <div className="mx-auto flex min-h-screen max-w-3xl flex-col px-5 py-8">
        <header className="flex flex-col gap-5">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div>
              <p className="text-xs uppercase tracking-widest text-white/60">লাইভ প্রিভিউ · Open-Meteo</p>
              <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">আজকের আবহাওয়া</h1>
            </div>
            <span className="rounded-full bg-white/10 px-3 py-1 text-[11px] text-white/70">কোনো API key লাগে না</span>
          </div>

          {/* শহর সার্চ */}
          <div ref={boxRef} className="relative">
            <div className="flex items-center gap-2 rounded-2xl border border-white/15 bg-white/10 px-4 py-3 backdrop-blur-md focus-within:border-white/40">
              <span className="text-lg">🔍</span>
              <input
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value);
                  setOpen(true);
                }}
                onFocus={() => setOpen(true)}
                placeholder="শহরের নাম লিখুন — যেমন ঢাকা, London, টোকিও"
                aria-label="শহর খুঁজুন"
                className="w-full bg-transparent text-sm outline-none placeholder:text-white/40"
              />
              {searching && <span className="h-3 w-3 animate-spin rounded-full border-2 border-white/30 border-t-white" />}
            </div>

            {open && query.trim().length >= 2 && (
              <ul className="absolute z-20 mt-2 max-h-64 w-full overflow-auto rounded-2xl border border-white/10 bg-slate-900/95 shadow-2xl backdrop-blur">
                {results.length === 0 && (
                  <li className="px-4 py-3 text-sm text-white/50">
                    {searching ? 'খোঁজা হচ্ছে…' : 'কোনো শহর পাওয়া যায়নি'}
                  </li>
                )}
                {results.map((r) => (
                  <li key={r.id}>
                    <button
                      onClick={() => pick(r)}
                      className="flex w-full items-center justify-between gap-3 px-4 py-2.5 text-left text-sm hover:bg-white/10"
                    >
                      <span className="font-medium">{r.name}</span>
                      <span className="text-xs text-white/50">{[r.admin1, r.country].filter(Boolean).join(', ')}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="flex flex-wrap gap-1.5">
            {QUICK.map((c) => (
              <button
                key={c.name}
                onClick={() => pick(c)}
                className={
                  'rounded-full px-3 py-1.5 text-xs font-medium transition ' +
                  (c.name === place.name
                    ? 'bg-white text-slate-900 shadow-lg'
                    : 'bg-white/10 text-white/80 hover:bg-white/20')
                }
              >
                {c.name}
              </button>
            ))}
          </div>
        </header>

        <section className="mt-7 rounded-3xl border border-white/10 bg-white/10 p-6 shadow-2xl backdrop-blur-md sm:p-8">
          {status === 'loading' && (
            <div className="animate-pulse space-y-4" aria-busy="true">
              <div className="h-3 w-28 rounded bg-white/20" />
              <div className="h-14 w-40 rounded bg-white/20" />
              <div className="flex gap-3">
                <div className="h-16 w-24 rounded-xl bg-white/10" />
                <div className="h-16 w-24 rounded-xl bg-white/10" />
              </div>
              <p className="text-xs text-white/50">{place.name}-এর আবহাওয়া আনা হচ্ছে…</p>
            </div>
          )}

          {status === 'error' && (
            <div className="rounded-xl border border-rose-300/30 bg-rose-500/10 p-4 text-sm text-rose-100">
              <p className="font-semibold">আবহাওয়া আনা যায়নি</p>
              <p className="mt-1 text-rose-200/80">{error}</p>
              <button
                onClick={() => setTick((t) => t + 1)}
                className="mt-3 rounded-lg bg-white/15 px-3 py-1.5 text-xs font-medium hover:bg-white/25"
              >
                আবার চেষ্টা করুন
              </button>
            </div>
          )}

          {status === 'ready' && current && (
            <div className="flex flex-wrap items-end justify-between gap-6">
              <div>
                <p className="text-sm text-white/70">
                  {meta.label} · {place.name}
                  {place.region ? ' · ' + place.region : ''}
                </p>
                <div className="mt-1 flex items-start gap-2">
                  <span className="text-6xl leading-none">{meta.icon}</span>
                  <span className="text-6xl font-black leading-none tracking-tighter">{Math.round(current.temperature_2m)}°</span>
                </div>
                <p className="mt-2 text-sm text-white/70">অনুভূত {Math.round(current.apparent_temperature)}°</p>
              </div>
              <dl className="grid grid-cols-2 gap-3 text-sm">
                <div className="rounded-xl bg-black/20 px-4 py-3">
                  <dt className="text-[11px] uppercase tracking-wider text-white/50">আর্দ্রতা</dt>
                  <dd className="mt-0.5 font-semibold">{Math.round(current.relative_humidity_2m)}%</dd>
                </div>
                <div className="rounded-xl bg-black/20 px-4 py-3">
                  <dt className="text-[11px] uppercase tracking-wider text-white/50">বাতাস</dt>
                  <dd className="mt-0.5 font-semibold">{Math.round(current.wind_speed_10m)} কিমি/ঘণ্টা</dd>
                </div>
                <div className="rounded-xl bg-black/20 px-4 py-3">
                  <dt className="text-[11px] uppercase tracking-wider text-white/50">দিন/রাত</dt>
                  <dd className="mt-0.5 font-semibold">{current.is_day ? 'দিন' : 'রাত'}</dd>
                </div>
                <div className="rounded-xl bg-black/20 px-4 py-3">
                  <dt className="text-[11px] uppercase tracking-wider text-white/50">কোড</dt>
                  <dd className="mt-0.5 font-semibold">{current.weather_code}</dd>
                </div>
              </dl>
            </div>
          )}
        </section>

        {daily && status === 'ready' && (
          <section className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-5">
            {daily.time.map((day, i) => {
              const d = WEATHER_CODES[daily.weather_code[i]] || { label: '—', icon: '🌡️' };
              const weekday = DAYS[new Date(day + 'T00:00:00').getDay()];
              return (
                <div key={day} className="rounded-2xl border border-white/10 bg-white/5 px-3 py-3 text-center">
                  <p className="text-[11px] uppercase tracking-wider text-white/50">{weekday}</p>
                  <p className="mt-1 text-2xl">{d.icon}</p>
                  <p className="mt-1 text-sm font-semibold">{Math.round(daily.temperature_2m_max[i])}°</p>
                  <p className="text-xs text-white/50">{Math.round(daily.temperature_2m_min[i])}°</p>
                </div>
              );
            })}
          </section>
        )}

        <footer className="mt-auto pt-8 text-center text-[11px] text-white/40">
          SupremeAI লাইভ প্রিভিউ · ডেটা: api.open-meteo.com · ব্যাকএন্ড ছাড়াই ব্রাউজারে চলে
        </footer>
      </div>
    </main>
  );
}
'''

_WEATHER_MAIN = """import React from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import './index.css';

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
"""

_WEATHER_CSS = """html, body { height: 100%; }
body { margin: 0; font-family: system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif; }
"""

_TASKS_APP = '''import { useMemo, useState } from 'react';

type Task = { id: number; title: string; done: boolean; tag: 'design' | 'build' | 'ship' };

const SEED: Task[] = [
  { id: 1, title: 'Render a real preview, not just code', done: true, tag: 'build' },
  { id: 2, title: 'Wire the studio editor', done: true, tag: 'design' },
  { id: 3, title: 'Ship the weather app', done: false, tag: 'ship' },
];

const TAGS: Record<Task['tag'], string> = {
  design: 'bg-violet-100 text-violet-700',
  build: 'bg-sky-100 text-sky-700',
  ship: 'bg-emerald-100 text-emerald-700',
};

export default function App() {
  const [tasks, setTasks] = useState<Task[]>(SEED);
  const [draft, setDraft] = useState<string>('');
  const remaining = useMemo(() => tasks.filter((t) => !t.done).length, [tasks]);

  function add(e: React.FormEvent) {
    e.preventDefault();
    const title = draft.trim();
    if (!title) return;
    setTasks((prev) => [...prev, { id: Date.now(), title, done: false, tag: 'build' }]);
    setDraft('');
  }

  return (
    <main className="mx-auto max-w-xl px-6 py-10">
      <header className="mb-8 flex items-end justify-between">
        <div>
          <h1 className="text-3xl font-black tracking-tight text-slate-900">Today</h1>
          <p className="mt-1 text-sm text-slate-500">{remaining} open · {tasks.length - remaining} done</p>
        </div>
        <span className="rounded-full bg-slate-900 px-3 py-1 text-xs font-semibold text-white">Live</span>
      </header>

      <form onSubmit={add} className="mb-6 flex gap-2">
        <input
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder="Add a task…"
          className="flex-1 rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-sm outline-none focus:border-slate-900"
        />
        <button type="submit" className="rounded-xl bg-slate-900 px-4 py-2.5 text-sm font-semibold text-white hover:bg-slate-800">
          Add
        </button>
      </form>

      <ul className="space-y-2">
        {tasks.map((t) => (
          <li key={t.id} className="group flex items-center gap-3 rounded-xl border border-slate-200 bg-white px-3 py-2.5 shadow-sm">
            <input
              type="checkbox"
              checked={t.done}
              onChange={() => setTasks((prev) => prev.map((x) => (x.id === t.id ? { ...x, done: !x.done } : x)))}
              className="h-4 w-4 rounded"
            />
            <span className={'flex-1 text-sm ' + (t.done ? 'text-slate-400 line-through' : 'text-slate-800')}>{t.title}</span>
            <span className={'rounded-full px-2 py-0.5 text-[11px] font-semibold ' + TAGS[t.tag]}>{t.tag}</span>
            <button
              onClick={() => setTasks((prev) => prev.filter((x) => x.id !== t.id))}
              className="text-xs text-slate-300 opacity-0 transition group-hover:opacity-100 hover:text-rose-600"
            >remove</button>
          </li>
        ))}
        {tasks.length === 0 && (
          <li className="rounded-xl border border-dashed border-slate-300 px-4 py-10 text-center text-sm text-slate-400">
            Nothing left. Enjoy the quiet.
          </li>
        )}
      </ul>
    </main>
  );
}
'''

_TASKS_MAIN = """import React from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import './index.css';

createRoot(document.getElementById('root')!).render(<App />);
"""

_TASKS_CSS = """body { margin: 0; background: #f8fafc; font-family: system-ui, -apple-system, 'Segoe UI', sans-serif; }
"""


DEMOS: dict[str, DemoProject] = {
    "weather": DemoProject(
        slug="weather",
        title="Weather app",
        summary="Live 5-day forecast (Open-Meteo, no API key) — React + TSX + Tailwind.",
        files=(
            ("index.html", _INDEX),
            ("src/main.tsx", _WEATHER_MAIN),
            ("src/App.tsx", _WEATHER_APP),
            ("src/index.css", _WEATHER_CSS),
        ),
    ),
    "tasks": DemoProject(
        slug="tasks",
        title="Task board",
        summary="Stateful to-do list with tags, filters and inline editing — React + TypeScript.",
        files=(
            ("index.html", _INDEX),
            ("src/main.tsx", _TASKS_MAIN),
            ("src/App.tsx", _TASKS_APP),
            ("src/index.css", _TASKS_CSS),
        ),
    ),
}


def list_demos() -> list[dict[str, str]]:
    return [
        {"slug": d.slug, "title": d.title, "summary": d.summary, "url": f"/api/v1/preview/demo/{d.slug}"}
        for d in DEMOS.values()
    ]


def build_demo(slug: str):
    """Build a demo into a ready-to-serve bundle (raises KeyError/PreviewBuildError)."""
    demo = DEMOS[slug]
    files = [PreviewFile(path=path, content=content) for path, content in demo.files]
    built = build_preview(files, title=demo.title)
    return demo, built, files


__all__ = ["DEMOS", "DemoProject", "build_demo", "list_demos"]
