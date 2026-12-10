"""অফলাইন Tailwind সাবসেট — ভাগ রানটাইম ধ্রুবক (breakpoints / preflight / keyframes).

বাংলা মন্তব্য
==============
লাইভ-প্রিভিউ কোনো CDN বান্ডল নামায় না; প্রজেক্টে যে utility ক্লাসগুলো
*আসলে ব্যবহৃত* হয়েছে সেগুলোর CSS এখানে তৈরি হয়। প্যাকেজটি ইচ্ছাকৃতভাবে
ভাগ করা: token টেবিল, রানটাইম ধ্রুবক, এবং declaration-রেজোলিউশন আলাদা —
নাহলে এক ফাইলই ৬৮০+ লাইনের monolith হয়ে যায় (repo-র new-code budget)।
"""

from __future__ import annotations

import re

_BREAKPOINTS = {"sm": "640px", "md": "768px", "lg": "1024px", "xl": "1280px", "2xl": "1536px"}

# Tailwind preflight-এর সংক্ষিপ্ত রূপ — প্রিভিউ যেন প্রজেক্টের লুকটাই দেখায়
_PREFLIGHT = """*,::before,::after{box-sizing:border-box;border-width:0;border-style:solid;border-color:#e5e7eb}
html{line-height:1.5;-webkit-text-size-adjust:100%;font-family:ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,"Noto Sans",sans-serif}
body{margin:0;line-height:inherit}
h1,h2,h3,h4,h5,h6{font-size:inherit;font-weight:inherit;margin:0}
p,blockquote,figure,hr,pre{margin:0}
a{color:inherit;text-decoration:inherit}
b,strong{font-weight:bolder}
code,kbd,samp,pre{font-family:ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,monospace;font-size:1em}
small{font-size:80%}
table{border-collapse:collapse;text-indent:0;border-color:inherit}
button,input,optgroup,select,textarea{font-family:inherit;font-size:100%;font-weight:inherit;line-height:inherit;color:inherit;margin:0;padding:0}
button,[type=button],[type=reset],[type=submit]{-webkit-appearance:button;background-color:transparent;background-image:none;cursor:pointer}
textarea{resize:vertical}
input::placeholder,textarea::placeholder{opacity:1;color:#9ca3af}
img,svg,video,canvas,audio,iframe,embed,object{display:block;vertical-align:middle}
img,video{max-width:100%;height:auto}
ol,ul,menu{list-style:none;margin:0;padding:0}
[type=checkbox],[type=radio]{-webkit-appearance:none;appearance:none;padding:0;display:inline-block;vertical-align:middle;background-origin:border-box}
:disabled{cursor:not-allowed}
"""

_KEYFRAMES = """
@keyframes tw-spin{to{transform:rotate(360deg)}}
@keyframes tw-pulse{50%{opacity:.5}}
@keyframes tw-bounce{0%,100%{transform:translateY(-25%);animation-timing-function:cubic-bezier(.8,0,1,1)}50%{transform:none;animation-timing-function:cubic-bezier(0,0,.2,1)}}
@keyframes tw-ping{75%,100%{transform:scale(2);opacity:0}}
"""


_VARIANT_RE = re.compile(r"^(?:(sm|md|lg|xl|2xl|dark|hover|focus|focus-within|focus-visible|active|disabled|group-hover|first|last|odd|even|placeholder):)+(.+)$")
