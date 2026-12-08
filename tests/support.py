"""Shared test setup.

Every test runs against a fresh in-memory database, with no network and no
credentials. All names and addresses here are invented and use example.com;
the routing number is 021000021, a published JPMorgan Chase number used in
test fixtures everywhere. **No real affiliate ever appears in this
repository** — it is public.
"""

import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("DASHBOARD_PASSWORD", "test-password")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

TEST_ROUTING = "021000021"


class AppCase(unittest.TestCase):
    """A case with an app context and an empty database."""

    def setUp(self):
        import app as app_module
        from models import db

        self.app = app_module.app
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["TESTING"] = True
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.db = db
        db.drop_all()
        db.create_all()

    def tearDown(self):
        self.db.session.remove()
        self.db.drop_all()
        self.ctx.pop()

    # --- builders ---

    def quarter(self, label="Q3 2026", as_of=date(2026, 9, 30)):
        from models import Quarter

        q = Quarter(label=label, as_of=as_of, source="test.csv")
        self.db.session.add(q)
        self.db.session.flush()
        return q

    def affiliate(self, name="Dana Example", email=None, pct=33,
                  term="year_1", **kwargs):
        from models import Affiliate

        a = Affiliate(
            name=name,
            email=email or (name.split()[0].lower() + "@example.com"),
            deal_term=term,
            deal_pct=pct,
            **kwargs,
        )
        self.db.session.add(a)
        self.db.session.flush()
        return a

    def statement(self, affiliate, quarter, revenue=100000, eligible=100000,
                  earnings=33000, paid=0, reported=None, signups=500,
                  converted=100):
        from models import Statement

        s = Statement(
            quarter_id=quarter.id,
            affiliate_id=affiliate.id,
            deal_term=affiliate.deal_term,
            deal_pct=affiliate.deal_pct,
            lifetime_revenue_cents=revenue,
            eligible_revenue_cents=eligible,
            total_earnings_cents=earnings,
            paid_to_date_cents=paid,
            reported_owed_cents=reported,
            full_onboards=signups,
            converted_onboards=converted,
        )
        self.db.session.add(s)
        self.db.session.flush()
        return s

    # So a test can pass bank_details="" and mean it, rather than falling
    # through to the default.
    DEFAULT = object()

    def payout(self, affiliate, billing_name="Dana Example",
               bank_details=DEFAULT, last_invoice_number=None):
        from models import PayoutDetails

        if bank_details is self.DEFAULT:
            bank_details = (
                f"Bank: Test Bank  Account #: 1234567890  "
                f"Routing #: {TEST_ROUTING}"
            )

        d = PayoutDetails(
            affiliate_id=affiliate.id,
            billing_name=billing_name,
            address="1 Test Street, Springfield",
            phone="+1 555 0100",
            payee=billing_name,
            bank_details=bank_details,
            last_invoice_number=last_invoice_number,
        )
        self.db.session.add(d)
        self.db.session.flush()
        return d
