"""বাংলা (P5): main push-এ live Rank-1 update এখন queue ops job-এর প্রথম কাজ (label sync-এর আগে)।"""
from __future__ import annotations

import json
import os
import subprocess
import sys

from workflow_split_support import unified_jobs  # noqa: E402 — unified umbrella + _ci-*.yml অংশ (একই রান)

JOBS = unified_jobs()


# Bangla (queue retired, continuation of #2336): push-time queue update/heal lanes retired with _ci-queue-ops.yml.


# Bangla (queue retired, continuation of #2336): push-time queue update/heal lanes retired with _ci-queue-ops.yml.
