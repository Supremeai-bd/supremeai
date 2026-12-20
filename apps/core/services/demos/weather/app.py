"""Weather ডেমো — React কম্পোনেন্ট (বাংলা UI, শহর-সার্চ + পূর্বাভাস)।"""

from __future__ import annotations

__all__ = ["_WEATHER_APP"]

_WEATHER_APP = '''import { useEffect, useRef, useState } from 'react';
import { DAYS, QUICK, WEATHER_CODES, gradientFor } from './types';
import type { Current, Daily, Place } from './types';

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
