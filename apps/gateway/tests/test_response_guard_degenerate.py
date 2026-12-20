"""Degenerate repetition-loop detector (`is_degenerate_repetition`) — contract tests.

WHY (the user problem): a Bengali story request got a 2xx reply whose body was
"গরু গরু গরু…" for thousands of tokens — a small model's greedy-decode loop.
HTTP status never caught it, so it reached users untouched. These tests pin the
detector's contract: real loops MUST fire, normal repetition MUST pass.
"""

from gateway.service.response_guard import (
    DEGENERATE_STREAM_TAIL_CHARS,
    is_degenerate_repetition,
)

# বাংলা মন্তব্য: ইউজার রিপোর্ট করা ব্যর্থতার আকৃতি — শিরোনাম + এক বাক্য ঠিক,
# তারপর একই শব্দের অসীম লুপ। এই আকৃতি ছাড়া পতাকা মানে quality failover ভাঙা।
_COW_LOOP = "**১. গরু আর গরুর গোপন কাহিনী**\nএকদা গরুর রাজ্য হইতেছে, জেথায় গরু " + ("গরু " * 400)
_POOR_LOOP = (
    "**গল্প: “মিছরির মজার দুঃসাহস”**\n"
    "একদা গরিব গ্রামত এক মিছরি নামের ছোট্ট বিড়াল থাকত। মিছরি হইতেছে " + ("গরিব " * 400)
)
_STORY = (
    "গ্রামের প্রান্তে ছোট্ট একটা দোকান ছিল। রফিক চাচা প্রতিদিন সকালে দোকান খুলতেন। "
    "বাচ্চারা মিছরি কিনত, বড়রা চায়ের সাথে গল্প গুনত। একদিন বৃষ্টি নামল, দোকানের টিনের "
    "ছাদে ঠকঠক শব্দ। রফিক চাচা হাসলেন, বললেন গল্পটা তখনই শুরু হবে। গল্পটা শুনতে সবাই "
    "জড়ো হলো, পুরো পাড়া ভরে গেল গল্পে। বিকেলে বৃষ্টি থেমে গেল, রোদ উঠল, বাচ্চারা মাঠে ছুটল।"
)


def test_bengali_word_loops_fire():
    assert is_degenerate_repetition(_COW_LOOP) is True
    assert is_degenerate_repetition(_POOR_LOOP) is True


def test_english_word_loop_fires():
    text = "Once upon a time there was a cow. The cow said " + ("the " * 300)
    assert is_degenerate_repetition(text) is True


def test_bigram_and_phrase_loops_fire():
    assert is_degenerate_repetition("গরু আর " * 200) is True
    assert is_degenerate_repetition("সে বলল চলো ঘরে ফিরি " * 60) is True


def test_normal_bengali_story_passes():
    assert is_degenerate_repetition(_STORY) is False


def test_normal_english_paragraph_passes():
    text = (
        "The gateway routes each chat request through a bounded cascade. "
        "Providers compete on observed latency, remaining free quota and recent "
        "failures, so a healthy slot wins rotation without any static bias. "
        "When a candidate fails, the next approved model is attempted within "
        "the same deadline budget, keeping the reply within its latency promise."
    )
    assert is_degenerate_repetition(text) is False


def test_code_and_markdown_rules_pass():
    # বাংলা মন্তব্য: বিরামচিহ্ন/আন্ডারলাইন \w টোকেন নয় — markdown rule, কোড পাস করবে।
    code = (
        "def process(items):\n    result = []\n    for item in items:\n"
        "        result.append(str(item).strip().lower())\n" * 4
    )
    rule = "Title\n" + ("-" * 80) + "\nSome real content follows here with enough length to evaluate."
    assert is_degenerate_repetition(code) is False
    assert is_degenerate_repetition(rule) is False


def test_below_minimum_length_never_flags():
    assert is_degenerate_repetition("গরু গরু গরু") is False
    assert is_degenerate_repetition("the the the") is False


def test_hostile_inputs_never_raise():
    assert is_degenerate_repetition(None) is False
    assert is_degenerate_repetition("") is False
    assert is_degenerate_repetition(12345) is False
    # বাংলা মন্তব্য: non-str ইনপুট str()-এ রূপান্তরিত হয় — ফলাফল সবসময় bool,
    # কখনো exception নয় (repeated "x" সত্যিই লুপের মতো দেখায়, True-ই সঠিক)।
    assert isinstance(is_degenerate_repetition(["x"] * 50), bool)


def test_tail_chars_bounds_analysis_to_the_tail():
    # বাংলা মন্তব্য: streaming watchdog-এ কেবল সাম্প্রতিক tail প্রমাণ দেয় —
    # লুপ tail-এ থাকলে ধরা পড়ে, tail পরিষ্কার হলে পাস করে।
    assert is_degenerate_repetition(_STORY + " " + ("গরু " * 50), tail_chars=DEGENERATE_STREAM_TAIL_CHARS) is True
    assert is_degenerate_repetition(_STORY, tail_chars=DEGENERATE_STREAM_TAIL_CHARS) is False
    # লুপ শুধু head-এ, tail (শেষ ৩০০ অক্ষর) স্বাভাবিক → tail-view পাস করে।
    assert is_degenerate_repetition(("গরু " * 60) + _STORY, tail_chars=300) is False


def test_tail_share_rule_fires_without_consecutive_run():
    # বাংলা মন্তব্য: run-ছাড়াও tail-এর ≥60% এক টোকেন দখল করলে লুপ। প্যাটার্নটি
    # ইচ্ছাকৃতভাবে non-cyclic (run ≤ 2, shingle-cover < 70%) যেন কেবল share
    # নিয়মই এটি ধরে।
    tokens = ["গরু", "গরু", "বক্তব্য", "গরু", "গরু", "বিষয়"] * 60
    assert is_degenerate_repetition(" ".join(tokens)) is True
