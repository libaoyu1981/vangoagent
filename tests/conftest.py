"""保证从仓库根可 import vango_harness / app。"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Test collection imports the real-mode gateway.  This isolated signing key is
# deliberately process-local and ensures startup policy is tested without
# ever weakening the production configuration requirement.
os.environ.setdefault("VANGO_AUDIT_HMAC_SECRET", "pytest-isolated-audit-signing-key")
# `app.gateway.main` declares this project data source as a required startup
# setting. Gateway licensing tests do not connect to PostgreSQL, but a clean CI
# checkout must not depend on a developer's untracked `.env` to reach the
# entitlement middleware.
os.environ.setdefault("BIAO_PG_DSN", "postgresql://pytest:pytest@127.0.0.1:5432/pytest")
