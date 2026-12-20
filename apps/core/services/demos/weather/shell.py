"""Weather ডেমো — এন্ট্রি + CSS।"""

from __future__ import annotations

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


_WEATHER_PRELUDE = '''/* বাংলা: শহর-সার্চ Open-Meteo geocoding (কী-লাগে-না, CORS-ওপেন) → খোঁজার
   সাথে সাথে সাজেশন; বেছে নিলে ৫-দিনের পূর্বাভাস। সব UI লেখা বাংলায়। */

export type Place = { id: number; name: string; admin1?: string; country: string; lat: number; lon: number };

export const QUICK: { name: string; lat: number; lon: number; region: string }[] = [
  { name: 'ঢাকা', lat: 23.8103, lon: 90.4125, region: 'বাংলাদেশ' },
  { name: 'চট্টগ্রাম', lat: 22.3569, lon: 91.7832, region: 'বাংলাদেশ' },
  { name: 'সিলেট', lat: 24.8949, lon: 91.8687, region: 'বাংলাদেশ' },
  { name: 'লন্ডন', lat: 51.5072, lon: -0.1276, region: 'যুক্তরাজ্য' },
  { name: 'টোকিও', lat: 35.6762, lon: 139.6503, region: 'জাপান' },
];

export const WEATHER_CODES: Record<number, { label: string; icon: string }> = {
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

export const DAYS = ['রবি', 'সোম', 'মঙ্গল', 'বুধ', 'বৃহঃ', 'শুক্র', 'শনি'];

export type Current = {
  temperature_2m: number;
  relative_humidity_2m: number;
  apparent_temperature: number;
  wind_speed_10m: number;
  weather_code: number;
  is_day: number;
};

export type Daily = {
  time: string[];
  temperature_2m_max: number[];
  temperature_2m_min: number[];
  weather_code: number[];
};

export function gradientFor(code: number, isDay: number): string {
  if (!isDay) return 'from-indigo-950 via-slate-900 to-slate-950';
  if ([0, 1].includes(code)) return 'from-sky-500 via-sky-700 to-slate-900';
  if ([2, 3, 45, 48].includes(code)) return 'from-slate-500 via-slate-700 to-slate-900';
  return 'from-slate-700 via-slate-800 to-slate-950';
}
'''
