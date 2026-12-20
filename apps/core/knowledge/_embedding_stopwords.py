"""English and Bengali stopwords for the degraded hash embedder (issue #442)."""
# বাংলা মন্তব্য (#2297 R3-1b): core/knowledge/embeddings.py-কে 450-লাইন বাজেটের
# মধ্যে রাখতে এবং অপ্রয়োজনীয় ডুপ্লিকেট এড়াতে stopword সেটটি আলাদা করা হলো।
from __future__ import annotations

_ENGLISH = (
    "a an the and or but if then else when while of to in on at by for with from as is "
    "are was were be been being am do does did doing have has had having i you he she it "
    "we they me him her us them my your his its our their this that these those there "
    "here what which who whom whose why how can could should would will shall may might "
    "must about into over under again further once all any both each few more most other "
    "some such no nor not only own same so than too very just also get got make made want "
    "need use used using please help"
)
_BENGALI = (
    "কিভাবে কী কি এবং বা তবে যদি তাহলে যখন থেকে সাথে জন্য দিয়ে হয় হবে করে করা করতে আমি "
    "আমার তুমি তোমার সে তার আমরা তারা এই সেই ঐ কোথায় কেন কখন কীভাবে করুন দিন হলো না আছে "
    "ছিল হয়েছে"
)

STOPWORDS: frozenset[str] = frozenset(f"{_ENGLISH} {_BENGALI}".split())
