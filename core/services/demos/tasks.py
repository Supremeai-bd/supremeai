"""Tasks demo — স্টেটফুল টাস্ক-বোর্ড: ট্যাগ, ফিল্টার, ইনলাইন এডিট।"""

from __future__ import annotations

from core.services.demos.model import DemoProject, _INDEX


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


TASKS_PROJECT = DemoProject(
    slug="tasks",
    title="Task board",
    summary="স্টেটফুল টাস্ক-বোর্ড: ট্যাগ, ফিল্টার, ইনলাইন এডিট — React + TypeScript।",
    files=(
        ("index.html", _INDEX),
        ("src/main.tsx", _TASKS_MAIN),
        ("src/App.tsx", _TASKS_APP),
        ("src/index.css", _TASKS_CSS),
    ),
)
