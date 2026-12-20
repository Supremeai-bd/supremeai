"""শেয়ার্ড টেস্ট-ফিক্সচার: একটি ছোট React প্রজেক্ট + bundle-বের করার হেল্পার।

বাংলা: ``test_live_preview.py`` ও ``test_live_preview_links.py`` দুটোই এই
প্রজেক্টে বিল্ড চালায় — এক কপি রাখলে ডুপ্লিকেশন হতো, তাই এখানে।
"""

from __future__ import annotations

import pytest

from core.services.live_preview import build_preview


WEATHER_PROJECT: list[dict[str, str]] = [
    {
        "path": "index.html",
        "content": (
            "<!DOCTYPE html><html lang=\"en\"><head><title>আবহাওয়া</title></head>"
            "<body><div id=\"root\"></div>"
            "<script type=\"module\" src=\"/src/main.tsx\"></script></body></html>"
        ),
    },
    {
        "path": "src/main.tsx",
        "content": (
            "import React from 'react';\n"
            "import { createRoot } from 'react-dom/client';\n"
            "import App from './App';\n"
            "import './index.css';\n"
            "createRoot(document.getElementById('root')!).render(<React.StrictMode><App /></React.StrictMode>);\n"
        ),
    },
    {
        "path": "src/App.tsx",
        "content": (
            "import { useState } from 'react';\n"
            "import Card from './components/Card';\n"
            "interface Props { label: string }\n"
            "export default function App({ label }: Props) {\n"
            "  const [n, setN] = useState<number>(0);\n"
            "  return <main className=\"min-h-screen bg-slate-900 text-white p-8\">\n"
            "    <Card title={label + n} />\n"
            "    <button className=\"rounded-lg bg-blue-600 px-4 py-2\" onClick={() => setN(n + 1)}>+1</button>\n"
            "  </main>;\n"
            "}\n"
        ),
    },
    {
        "path": "src/components/Card.tsx",
        "content": (
            "export type CardProps = { title: string };\n"
            "export default function Card({ title }: CardProps) {\n"
            "  return <h1 className=\"text-2xl font-bold\">{title}</h1>;\n"
            "}\n"
        ),
    },
    {"path": "src/index.css", "content": "body { margin: 0; background: #0f172a; }\n"},
]



@pytest.fixture()
def built():
    return build_preview(WEATHER_PROJECT, title="Weather")


def _bundled_source(html: str) -> str:
    r"""ইনলাইন বান্ডল-স্ক্রিপ্টের বডি (``<\/script`` আনএস্কেপ করে)।"""
    marker = 'id="supremeai-preview-source">'
    start = html.index(marker) + len(marker)
    end = html.index("</script>", start)
    return html[start:end].replace("<\\/script", "</script")
