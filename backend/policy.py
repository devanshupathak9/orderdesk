"""OrderDesk refund policy: the single, deterministic source of truth.

These are code constants on purpose (not env vars, not prompt text): the model cannot change
them, and a stray .env value cannot loosen them.
"""

# Auto-approval only for amounts STRICTLY below this (₹499 auto, ₹500 goes to Finance).
AUTO_REFUND_MAX_EXCLUSIVE_INR = 500

# "Clean history": auto-approval also requires few recent refunds.
HISTORY_AUTO_WINDOW_DAYS = 30
MAX_AUTO_REFUNDS_IN_WINDOW = 1  # already 2+ auto-approved in 30 days -> Finance review
HISTORY_REQUEST_WINDOW_DAYS = 90
MAX_REFUND_REQUESTS_IN_WINDOW = 2  # already 3+ approved/pending in 90 days -> Finance review

DEFAULT_RETURN_WINDOW_DAYS = 14

POLICY_SUMMARY = (
    f"Refunds under ₹{AUTO_REFUND_MAX_EXCLUSIVE_INR} are approved instantly when the account has a "
    "clean refund history; every other eligible refund is reviewed by our Finance team. Delivered "
    "items must be inside the product's return window; non-returnable items (0-day window), "
    "unpaid cash-on-delivery orders and in-transit orders cannot be refunded. Refunds are always "
    "for the full amount paid and are only filed after the customer confirms."
)
