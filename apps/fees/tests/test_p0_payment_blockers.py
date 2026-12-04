"""P0 payment-blocker tests (Batch A).

Covers the acceptance criteria in ~/workspace/your_files/p0-payment-blockers-plan.md
(Batch A) and school-payment-analysis-2026-12-04.md §4 P0 #1-7, §8.4:

- forged direct POST /api/v1/fees/payments/ with status=successful is rejected
  and does not change any invoice;
- verify/webhook with a fake status string and no server validation is rejected;
- a genuine SSLCommerz callback (correct tran_id + val_id, mocked server
  validation returning VALID with matching amount) settles; a forged one does not;
- reconcile does not fail a payment that was actually paid / has no real val_id
  (never mark FAILED when val_id is missing or is the sessionkey);
- amount mismatch does not settle;
- counter collection by a user who is not staff / guardian-of-student is rejected;
- Payment.completed_at is set only on successful server verification, never on
  initiation, and payment_date is unchanged;
- DRAFT invoice handling is documented as currently coded (see the DRAFT test).

Style note: the existing fee tests are pytest-style (pytest fixtures +
rest_framework.test.APIClient), NOT Django TestCase / APITestCase — this file
copies that convention exactly (same fixture shape as test_gateways.py /
test_payments.py) so it runs under the same runner.

Mocking note: gateway server calls are mocked with unittest.mock.patch on
`requests.post` / `requests.get`, exactly as test_gateways.py does. No real
network call is ever made. Direct patching of an adapter ``verify()`` method
was NOT possible in this slice (adapter signatures were not read here — the
service/views agent owns gateways/*.py); the requests-level mocks are the
faithful equivalent, because the existing tests show validation goes through
``requests.get``. See test_adapter_verify_direct_is_skipped.

Contract decisions the service/views agent must honour (these tests pin them):
- ``complete_online_payment()`` must NEVER settle on failed verification or
  amount mismatch. Whether it raises or returns the unsettled payment is its
  choice; the negative-path tests below accept either, and assert the
  invariant (payment not SUCCESSFUL, invoice unchanged, completed_at None).
  Tighten to ``pytest.raises(...)`` once the choice is made (see _attempt_completion).
- A forged direct create must be rejected (400/403) OR, if the implementing
  agent chooses the read-only-serializer variant of plan fix #6, accepted
  only as an INITIATED payment that settles nothing (see
  test_forged_direct_payment_post_is_rejected).
- Failed verify/webhook must never return a success body. The tests accept
  400/403, or 200 with a non-success status (e.g. {"status": "ignored"}),
  and always assert the outcome (no settlement).
"""

from datetime import date, time, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
import requests
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from apps.academics.models import ClassLevel, Section
from apps.accounts.models import UserType
from apps.accounts.test_helpers import make_user
from apps.fees.models import (
    FeeHead,
    FeeStructure,
    FeeStructureItem,
    FeeType,
    Invoice,
    InvoiceStatus,
    InvoiceType,
    Payment,
    PaymentMethod,
    PaymentStatus,
    RecurrenceType,
)
from apps.fees.serializers import PaymentSerializer
from apps.fees.services import (
    complete_online_payment,
    generate_single_student_invoice,
    initiate_online_payment,
    record_counter_payment,
)
from apps.fees.tasks import reconcile_pending_payments_task
from apps.institutions.models import AcademicSession, Branch, Institution, Shift
from apps.students.models import Student, StudentEnrollment


# ---------------------------------------------------------------------------
# Sandbox gateway credentials (Batch A, test-only dummy values — never real
# keys). The hardened adapters raise GatewayConfigurationError at init when
# a credential is missing, so every test that initiates / verifies a
# payment needs these set. Network calls are still mocked in every test.
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _p0_gateway_sandbox_env(monkeypatch) -> None:
    monkeypatch.setenv("SSLCOMMERZ_STORE_ID", "test-ssl-store")
    monkeypatch.setenv("SSLCOMMERZ_STORE_PASSWD", "test-ssl-passwd")
    monkeypatch.setenv("SSLCOMMERZ_IS_SANDBOX", "true")
    monkeypatch.setenv("BKASH_APP_KEY", "test-bkash-key")
    monkeypatch.setenv("BKASH_APP_SECRET", "test-bkash-secret")
    monkeypatch.setenv("BKASH_USERNAME", "test-bkash-user")
    monkeypatch.setenv("BKASH_PASSWORD", "test-bkash-pass")
    monkeypatch.setenv("NAGAD_MERCHANT_ID", "test-nagad-merchant")
    monkeypatch.setenv("NAGAD_MERCHANT_PRIVATE_KEY", "test-nagad-private-key")
    monkeypatch.setenv("NAGAD_PUBLIC_KEY", "test-nagad-public-key")
    monkeypatch.setenv("NAGAD_BASE_URL", "https://sandboxapi.nagad.com.bd")
    monkeypatch.setenv("AAMARPAY_STORE_ID", "test-aamarpay-store")
    monkeypatch.setenv("AAMARPAY_SIGNATURE_KEY", "test-aamarpay-signature-key")


# ---------------------------------------------------------------------------
# Fixture (copied from test_gateways.py gateway_test_fixture, plus student_user)
# ---------------------------------------------------------------------------
@pytest.fixture
def p0_payment_fixture(db: None) -> dict:
    client = APIClient()
    inst = Institution.objects.create(name_en="P0 Test School", name_bn="পি০ টেস্ট স্কুল")
    branch = Branch.objects.create(institution=inst, name="Campus 1")
    session = AcademicSession.objects.create(
        institution=inst,
        name="Session 2026",
        start_date="2026-01-01",
        end_date="2026-12-31",
        is_current=True,
    )
    shift = Shift.objects.create(
        institution=inst,
        branch=branch,
        name="Day",
        start_time=time(8, 0),
        end_time=time(13, 0),
    )
    class_level = ClassLevel.objects.create(institution=inst, name="Class 8", code="C8", order=8)
    section = Section.objects.create(
        institution=inst,
        class_level=class_level,
        session=session,
        shift=shift,
        name="Section A",
    )

    admin_user = make_user(
        username="p0_admin",
        institution=inst,
        phone="+8801722003344",
    )
    admin_user.is_superuser = True
    admin_user.save()

    student_user = make_user(
        username="p0_student",
        institution=inst,
        phone="+8801722998877",
        user_type=UserType.STUDENT,
    )
    student = Student.objects.create(
        institution=inst,
        student_id="STU-P0-001",
        name_en="Karim Sheikh",
        name_bn="করিম শেখ",
        admission_date="2026-01-01",
        dob="2011-04-12",
        # Required by the hardened adapters: SSLCommerz/aamarPay refuse
        # to initiate without a real guardian phone on file.
        emergency_contact_phone="+8801712345678",
    )
    student_user.student_profile = student  # type: ignore[attr-defined]
    student_user.save()
    StudentEnrollment.objects.create(
        institution=inst,
        student=student,
        session=session,
        class_level=class_level,
        section=section,
        roll_no=5,
        enrollment_date="2026-01-01",
    )

    fee_head = FeeHead.objects.create(
        institution=inst,
        code="TUITION_8",
        name_en="Tuition Class 8",
        name_bn="বেতন অষ্টম শ্রেণি",
        fee_type=FeeType.TUITION,
        recurrence=RecurrenceType.MONTHLY,
    )
    structure = FeeStructure.objects.create(
        institution=inst,
        session=session,
        class_level=class_level,
        name="Class 8 Fees",
    )
    FeeStructureItem.objects.create(
        institution=inst,
        fee_structure=structure,
        fee_head=fee_head,
        amount=Decimal("1200.00"),
    )

    invoice = generate_single_student_invoice(
        student=student,
        session=session,
        invoice_type=InvoiceType.MONTHLY,
        billing_year=2026,
        billing_month=4,
        fee_structure=structure,
        due_date=date(2026, 4, 25),
        as_issued=True,
    )

    return {
        "client": client,
        "inst": inst,
        "admin_user": admin_user,
        "student_user": student_user,
        "student": student,
        "invoice": invoice,
        "structure": structure,
        "session": session,
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _attempt_completion(payment: Payment, payload: dict) -> Payment:
    """Call complete_online_payment, tolerating either Batch A contract choice.

    The fixed implementation may raise on failed verification / amount
    mismatch (fail loudly, plan fix #2) or return the unsettled payment.
    Either is acceptable; settling is not. Returns a refreshed payment.
    """
    try:
        completed = complete_online_payment(payment, payload)
    except Exception:
        payment.refresh_from_db()
        return payment
    completed.refresh_from_db()
    return completed


def _assert_not_settled(payment: Payment, invoice: Invoice) -> None:
    payment.refresh_from_db()
    invoice.refresh_from_db()
    assert payment.status != PaymentStatus.SUCCESSFUL
    assert payment.completed_at is None
    assert invoice.status != InvoiceStatus.PAID
    assert invoice.paid_amount == Decimal("0.00")
    assert invoice.due_amount == Decimal("1200.00")


def _mock_sslcommerz_session(*, sessionkey: str = "SSL_SESSION_KEY_12345") -> MagicMock:
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {
        "status": "SUCCESS",
        "sessionkey": sessionkey,
        "GatewayPageURL": f"https://sandbox.sslcommerz.com/gwprocess/v4/gw.php?Q={sessionkey}",
    }
    return resp


def _mock_sslcommerz_validation(*, valid: bool, tran_id: str, amount: str = "1200.00") -> MagicMock:
    resp = MagicMock()
    resp.status_code = 200
    if valid:
        resp.json.return_value = {
            "status": "VALID",
            "val_id": "VALID_SSL_9999",
            "tran_id": tran_id,
            "amount": amount,
            "currency": "BDT",
            "bank_tran_id": "BANK_TRX_8888",
        }
    else:
        resp.json.return_value = {
            "status": "INVALID",
            "val_id": "FAKE_VAL_ID",
            "tran_id": tran_id,
            "amount": amount,
        }
    return resp


def _initiate_sslcommerz_payment(data: dict) -> Payment:
    """Initiate a real SSLCommerz payment against the mocked session API.

    Mirrors test_sslcommerz_adapter_flow in test_gateways.py. Per the
    Batch A fix, create_session sends tran_id=str(payment.id) to the
    gateway and stores gateway_order_id=str(payment.id); the sessionkey
    is stored separately in gateway_payload["session_id"], never as
    gateway_order_id.
    """
    with patch("requests.post", return_value=_mock_sslcommerz_session()):
        res = initiate_online_payment(
            invoice=data["invoice"],
            payment_method=PaymentMethod.SSLCOMMERZ,
            urls={"success_url": "https://school.edu.bd/success"},
            payer_user=data["admin_user"],
        )
    payment = Payment.objects.get(id=res["payment_id"])
    assert payment.status == PaymentStatus.PENDING
    assert payment.completed_at is None  # never set at initiation
    return payment


# ---------------------------------------------------------------------------
# 1. Forged direct POST /api/v1/fees/payments/ with status=successful
# ---------------------------------------------------------------------------
@pytest.mark.django_db
def test_forged_direct_payment_post_is_rejected(p0_payment_fixture: dict) -> None:
    """P0 #3: a forged POST must not create a successful payment (plan fix #6).

    Accepts either legitimate implementation of fix #6:
    (a) create is blocked -> 400/403 (preferred, "rejected"); or
    (b) status/amount/payment_date/transaction_id/gateway_order_id/
        gateway_payload are read-only -> 201 but the stored payment is
        INITIATED, never SUCCESSFUL.
    Fails on current code, which stores status=successful verbatim.
    """
    data = p0_payment_fixture
    client: APIClient = data["client"]
    client.force_authenticate(user=data["admin_user"])
    invoice: Invoice = data["invoice"]

    resp = client.post(
        "/api/v1/fees/payments/",
        {
            "institution": str(data["inst"].id),
            "student": str(data["student"].id),
            "invoice": str(invoice.id),
            "payment_method": "sslcommerz",
            "amount": "1200.00",
            "status": "successful",
            "transaction_id": "FORGED-TRX-1",
            "gateway_order_id": "FORGED-ORDER-1",
            "idempotency_key": "FORGED-KEY-1",
            "payment_date": timezone.now().isoformat(),
            "gateway_payload": {"status": "VALID"},
            "notes": "forged",
        },
        format="json",
    )

    assert resp.status_code in (
        status.HTTP_400_BAD_REQUEST,
        status.HTTP_403_FORBIDDEN,
        status.HTTP_201_CREATED,
    )
    if resp.status_code == status.HTTP_201_CREATED:
        # Read-only-serializer variant: nothing the client sent may stick.
        assert resp.json().get("status") == PaymentStatus.INITIATED
        assert resp.json().get("transaction_id") in ("", None)

    assert Payment.objects.filter(
        invoice=invoice, status=PaymentStatus.SUCCESSFUL
    ).count() == 0
    invoice.refresh_from_db()
    assert invoice.status == InvoiceStatus.ISSUED
    assert invoice.paid_amount == Decimal("0.00")
    assert invoice.due_amount == Decimal("1200.00")


# ---------------------------------------------------------------------------
# 2. Verify / webhook with a fake status string and no server validation
# ---------------------------------------------------------------------------
@pytest.mark.django_db
def test_verify_with_fake_status_and_no_val_id_is_rejected(p0_payment_fixture: dict) -> None:
    """P0 #1/#6: POST /payments/verify/ with only a caller-supplied status
    string (no val_id, no server validation) must not settle anything.

    The gateway validation API is mocked to raise (unreachable), so any
    implementation that trusts the status string would settle — this test
    fails on current code and passes only after server-side verification.
    """
    data = p0_payment_fixture
    client: APIClient = data["client"]
    client.force_authenticate(user=data["admin_user"])
    payment = _initiate_sslcommerz_payment(data)

    with patch("requests.get", side_effect=requests.exceptions.ConnectionError("gateway down")):
        resp = client.post(
            "/api/v1/fees/payments/verify/",
            {
                "payment_id": str(payment.id),
                "status": "success",
                "trxID": "FAKE-TRX-123",
                "pay_status": "Successful",
                "bank_tran_id": "FAKE-BANK-1",
            },
            format="json",
        )

    # Rejected: 400/403, or 200 with a non-success body — never a success.
    assert resp.status_code in (
        status.HTTP_400_BAD_REQUEST,
        status.HTTP_403_FORBIDDEN,
        status.HTTP_200_OK,
    )
    if resp.status_code == status.HTTP_200_OK:
        assert resp.json().get("status") not in ("accepted", "successful", "completed")
    _assert_not_settled(payment, data["invoice"])


@pytest.mark.django_db
def test_verify_with_fake_val_id_is_rejected(p0_payment_fixture: dict) -> None:
    """P0 #1: verify with a val_id the gateway server says is INVALID must
    not settle, even when the caller also sends status=VALID."""
    data = p0_payment_fixture
    client: APIClient = data["client"]
    client.force_authenticate(user=data["admin_user"])
    payment = _initiate_sslcommerz_payment(data)

    mock_invalid = _mock_sslcommerz_validation(
        valid=False, tran_id=str(payment.id), amount="1200.00"
    )
    with patch("requests.get", return_value=mock_invalid):
        resp = client.post(
            "/api/v1/fees/payments/verify/",
            {
                "payment_id": str(payment.id),
                "val_id": "FAKE_VAL_ID",
                "status": "VALID",
            },
            format="json",
        )

    assert resp.status_code in (
        status.HTTP_400_BAD_REQUEST,
        status.HTTP_403_FORBIDDEN,
        status.HTTP_200_OK,
    )
    if resp.status_code == status.HTTP_200_OK:
        assert resp.json().get("status") not in ("accepted", "successful", "completed")
    _assert_not_settled(payment, data["invoice"])


@pytest.mark.django_db
def test_complete_online_payment_fails_loudly_when_gateway_unreachable(
    p0_payment_fixture: dict,
) -> None:
    """P0 #2: no mock fallback. If the gateway validation request raises,
    completion must not silently succeed (raise, or leave unsettled)."""
    data = p0_payment_fixture
    payment = _initiate_sslcommerz_payment(data)

    with patch("requests.get", side_effect=requests.exceptions.ConnectionError("gateway down")):
        result = _attempt_completion(payment, {"val_id": "VALID_SSL_9999"})

    assert result.status != PaymentStatus.SUCCESSFUL
    assert result.completed_at is None
    data["invoice"].refresh_from_db()
    assert data["invoice"].due_amount == Decimal("1200.00")


# ---------------------------------------------------------------------------
# 3. Genuine vs forged SSLCommerz webhook
# ---------------------------------------------------------------------------
@pytest.mark.django_db
def test_webhook_genuine_sslcommerz_callback_settles(p0_payment_fixture: dict) -> None:
    """P0 #7 (fixed): a genuine callback carries tran_id=str(payment.id)
    (what create_session sent) plus a real val_id. After fix #3 the
    webhook must find the payment by that tran_id and settle it.

    FAILS on current code: the webhook looks up gateway_order_id == tran_id,
    gateway_order_id holds the sessionkey, so this returns
    {"status": "ignored"} and never settles.
    """
    data = p0_payment_fixture
    client: APIClient = data["client"]
    payment = _initiate_sslcommerz_payment(data)
    invoice: Invoice = data["invoice"]
    # Batch A scheme (gateways/base.py): gateway_order_id is the merchant
    # order id, i.e. str(payment.id) — never the sessionkey.
    assert payment.gateway_order_id == str(payment.id)

    mock_valid = _mock_sslcommerz_validation(valid=True, tran_id=str(payment.id))
    with patch("requests.get", return_value=mock_valid):
        resp = client.post(
            "/api/v1/fees/payments/webhook/sslcommerz/",
            {
                "tran_id": str(payment.id),
                "val_id": "VALID_SSL_9999",
                "status": "VALID",
                "verify_sign": "REAL_SIGN",
            },
            format="json",
        )

    assert resp.status_code == status.HTTP_200_OK
    assert resp.json() == {"status": "accepted"}
    payment.refresh_from_db()
    assert payment.status == PaymentStatus.SUCCESSFUL
    assert payment.transaction_id == "BANK_TRX_8888"
    assert payment.completed_at is not None
    invoice.refresh_from_db()
    assert invoice.status == InvoiceStatus.PAID
    assert invoice.paid_amount == Decimal("1200.00")
    assert invoice.due_amount == Decimal("0.00")


@pytest.mark.django_db
def test_webhook_forged_sessionkey_as_tran_id_does_not_settle(
    p0_payment_fixture: dict,
) -> None:
    """P0 #7 (forged side): a callback using the sessionkey as tran_id must
    NOT match. On current code gateway_order_id == sessionkey, so a forged
    IPN using the sessionkey *would* match — this test fails until fix #3
    makes the lookup use the real tran_id (payment id)."""
    data = p0_payment_fixture
    client: APIClient = data["client"]
    payment = _initiate_sslcommerz_payment(data)

    mock_invalid = _mock_sslcommerz_validation(
        valid=False, tran_id="SSL_SESSION_KEY_12345"
    )
    with patch("requests.get", return_value=mock_invalid):
        resp = client.post(
            "/api/v1/fees/payments/webhook/sslcommerz/",
            {
                "tran_id": "SSL_SESSION_KEY_12345",  # sessionkey, NOT the tran_id
                "val_id": "FAKE_VAL_ID",
                "status": "VALID",
                "verify_sign": "FORGED_SIGN",
            },
            format="json",
        )

    assert resp.status_code == status.HTTP_200_OK
    assert resp.json().get("status") != "accepted"
    _assert_not_settled(payment, data["invoice"])


@pytest.mark.django_db
def test_webhook_correct_tran_id_but_invalid_val_id_does_not_settle(
    p0_payment_fixture: dict,
) -> None:
    """P0 #1 (webhook side): correct tran_id but a val_id the server says is
    INVALID, with a caller-supplied status=VALID, must not settle."""
    data = p0_payment_fixture
    client: APIClient = data["client"]
    payment = _initiate_sslcommerz_payment(data)

    mock_invalid = _mock_sslcommerz_validation(valid=False, tran_id=str(payment.id))
    with patch("requests.get", return_value=mock_invalid):
        resp = client.post(
            "/api/v1/fees/payments/webhook/sslcommerz/",
            {
                "tran_id": str(payment.id),
                "val_id": "FAKE_VAL_ID",
                "status": "VALID",
                "verify_sign": "FORGED_SIGN",
            },
            format="json",
        )

    assert resp.status_code == status.HTTP_200_OK
    assert resp.json().get("status") != "accepted"
    _assert_not_settled(payment, data["invoice"])


# ---------------------------------------------------------------------------
# 4. Amount mismatch does not settle (P0 #5 / plan fix #5)
# ---------------------------------------------------------------------------
@pytest.mark.django_db
def test_amount_mismatch_does_not_settle(p0_payment_fixture: dict) -> None:
    """Gateway-validated amount (৳100.00) < stored payment amount (৳1200.00):
    must not settle, must not change the invoice, completed_at stays None."""
    data = p0_payment_fixture
    payment = _initiate_sslcommerz_payment(data)

    mock_valid_small_amount = _mock_sslcommerz_validation(
        valid=True, tran_id=str(payment.id), amount="100.00"
    )
    with patch("requests.get", return_value=mock_valid_small_amount):
        result = _attempt_completion(payment, {"val_id": "VALID_SSL_9999"})

    assert result.status != PaymentStatus.SUCCESSFUL
    assert result.completed_at is None
    data["invoice"].refresh_from_db()
    assert data["invoice"].status == InvoiceStatus.ISSUED
    assert data["invoice"].paid_amount == Decimal("0.00")
    assert data["invoice"].due_amount == Decimal("1200.00")


# ---------------------------------------------------------------------------
# 5. Reconcile must not fail a payment that was actually paid / has no val_id
# ---------------------------------------------------------------------------
@pytest.mark.django_db
def test_reconcile_does_not_fail_payment_without_real_val_id(
    p0_payment_fixture: dict,
) -> None:
    """P0 #4 / plan fix #4: a 70-minute-old PENDING payment whose
    gateway_payload holds NO val_id (validation was never done correctly)
    must stay PENDING after reconcile — never FAILED.

    The mocked validation API answers INVALID for the sessionkey, which is
    what the server returns when asked to validate a sessionkey as a val_id.
    """
    data = p0_payment_fixture
    old_time = timezone.now() - timedelta(minutes=70)
    payment = Payment.objects.create(
        institution=data["inst"],
        student=data["student"],
        invoice=data["invoice"],
        amount=Decimal("1200.00"),
        payment_method=PaymentMethod.SSLCOMMERZ,
        status=PaymentStatus.PENDING,
        gateway_order_id="SSLCZ_SESSIONKEY_ABC",
        gateway_payload={},
        idempotency_key="P0-RECON-NOVALID-001",
    )
    Payment.objects.filter(id=payment.id).update(created_at=old_time)

    mock_invalid = _mock_sslcommerz_validation(
        valid=False, tran_id="SSLCZ_SESSIONKEY_ABC"
    )
    with patch("requests.get", return_value=mock_invalid):
        res = reconcile_pending_payments_task(
            institution_id=str(data["inst"].id),
            older_than_minutes=60,
        )

    assert res.get("reconciled", 0) == 0
    payment.refresh_from_db()
    assert payment.status == PaymentStatus.PENDING  # NOT failed
    assert payment.completed_at is None
    data["invoice"].refresh_from_db()
    assert data["invoice"].due_amount == Decimal("1200.00")


@pytest.mark.django_db
def test_reconcile_does_not_fail_payment_with_sessionkey_as_val_id(
    p0_payment_fixture: dict,
) -> None:
    """P0 #4, exact bug shape (§8.4): reconcile passes gateway_order_id
    (= sessionkey, not a val_id) as val_id. When the stored val_id IS the
    sessionkey and the server answers INVALID, the payment must stay
    PENDING, not be marked FAILED after 60 minutes."""
    data = p0_payment_fixture
    old_time = timezone.now() - timedelta(minutes=70)
    payment = Payment.objects.create(
        institution=data["inst"],
        student=data["student"],
        invoice=data["invoice"],
        amount=Decimal("1200.00"),
        payment_method=PaymentMethod.SSLCOMMERZ,
        status=PaymentStatus.PENDING,
        gateway_order_id="SSLCZ_SESSIONKEY_DEF",
        gateway_payload={"val_id": "SSLCZ_SESSIONKEY_DEF"},
        idempotency_key="P0-RECON-SESSKEY-001",
    )
    Payment.objects.filter(id=payment.id).update(created_at=old_time)

    mock_invalid = _mock_sslcommerz_validation(
        valid=False, tran_id="SSLCZ_SESSIONKEY_DEF"
    )
    with patch("requests.get", return_value=mock_invalid):
        res = reconcile_pending_payments_task(
            institution_id=str(data["inst"].id),
            older_than_minutes=60,
        )

    assert res.get("reconciled", 0) == 0
    payment.refresh_from_db()
    assert payment.status == PaymentStatus.PENDING  # NOT failed
    data["invoice"].refresh_from_db()
    assert data["invoice"].due_amount == Decimal("1200.00")


@pytest.mark.django_db
def test_reconcile_settles_genuinely_paid_payment(p0_payment_fixture: dict) -> None:
    """Positive control for the two tests above: a PENDING payment WITH a
    real val_id in gateway_payload, whose server validation returns VALID
    with the matching amount, IS settled by reconcile (not left pending,
    not failed)."""
    data = p0_payment_fixture
    old_time = timezone.now() - timedelta(minutes=70)
    payment = Payment.objects.create(
        institution=data["inst"],
        student=data["student"],
        invoice=data["invoice"],
        amount=Decimal("1200.00"),
        payment_method=PaymentMethod.SSLCOMMERZ,
        status=PaymentStatus.PENDING,
        gateway_order_id="SSLCZ_SESSIONKEY_GHI",
        gateway_payload={"val_id": "REAL_VAL_777"},
        idempotency_key="P0-RECON-REALVAL-001",
    )
    Payment.objects.filter(id=payment.id).update(created_at=old_time)

    # The adapter cross-checks validation tran_id == str(payment.id);
    # a sessionkey here would (correctly) be rejected.
    mock_valid = _mock_sslcommerz_validation(
        valid=True, tran_id=str(payment.id)
    )
    mock_valid.json.return_value["val_id"] = "REAL_VAL_777"
    with patch("requests.get", return_value=mock_valid):
        res = reconcile_pending_payments_task(
            institution_id=str(data["inst"].id),
            older_than_minutes=60,
        )

    assert res.get("reconciled", 0) == 1
    payment.refresh_from_db()
    assert payment.status == PaymentStatus.SUCCESSFUL
    assert payment.completed_at is not None
    data["invoice"].refresh_from_db()
    assert data["invoice"].status == InvoiceStatus.PAID


# ---------------------------------------------------------------------------
# 6. Counter collection authorisation (P0 #4/#5, plan fixes #7/#8)
# ---------------------------------------------------------------------------
@pytest.mark.django_db
def test_counter_payment_by_non_staff_non_guardian_is_rejected(
    p0_payment_fixture: dict,
) -> None:
    """A plain student user (not staff, not guardian-of-this-student) must
    get 403 on POST /payments/counter/ and nothing may be recorded.
    403 is the established pattern: test_api.py asserts a student creating
    a fee head gets HTTP_403_FORBIDDEN."""
    data = p0_payment_fixture
    client: APIClient = data["client"]
    client.force_authenticate(user=data["student_user"])
    invoice: Invoice = data["invoice"]

    resp = client.post(
        "/api/v1/fees/payments/counter/",
        {
            "student_id": str(data["student"].id),
            "invoice_id": str(invoice.id),
            "amount": "1200.00",
            "payment_method": "cash",
            "notes": "student paying own fees at counter",
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_403_FORBIDDEN
    assert Payment.objects.filter(invoice=invoice).count() == 0
    invoice.refresh_from_db()
    assert invoice.paid_amount == Decimal("0.00")
    assert invoice.due_amount == Decimal("1200.00")


@pytest.mark.django_db
def test_counter_payment_unauthenticated_is_rejected(p0_payment_fixture: dict) -> None:
    data = p0_payment_fixture
    client: APIClient = data["client"]
    resp = client.post(
        "/api/v1/fees/payments/counter/",
        {
            "student_id": str(data["student"].id),
            "invoice_id": str(data["invoice"].id),
            "amount": "1200.00",
            "payment_method": "cash",
        },
        format="json",
    )
    assert resp.status_code == status.HTTP_401_UNAUTHORIZED
    assert Payment.objects.filter(invoice=data["invoice"]).count() == 0


# ---------------------------------------------------------------------------
# 7. Payment.completed_at semantics (plan fix #10)
# ---------------------------------------------------------------------------
@pytest.mark.django_db
def test_completed_at_set_only_on_successful_verification(
    p0_payment_fixture: dict,
) -> None:
    """completed_at is None after initiation, set on successful server
    verification, and payment_date (initiation time) is unchanged."""
    data = p0_payment_fixture
    payment = _initiate_sslcommerz_payment(data)
    initiated_at = payment.payment_date
    assert payment.completed_at is None

    before = timezone.now()
    mock_valid = _mock_sslcommerz_validation(valid=True, tran_id=str(payment.id))
    with patch("requests.get", return_value=mock_valid):
        completed = complete_online_payment(payment, {"val_id": "VALID_SSL_9999"})
    after = timezone.now()

    assert completed.status == PaymentStatus.SUCCESSFUL
    assert completed.completed_at is not None
    assert before <= completed.completed_at <= after
    assert completed.payment_date == initiated_at  # unchanged


@pytest.mark.django_db
def test_completed_at_not_set_on_failed_verification(p0_payment_fixture: dict) -> None:
    data = p0_payment_fixture
    payment = _initiate_sslcommerz_payment(data)
    initiated_at = payment.payment_date

    mock_invalid = _mock_sslcommerz_validation(valid=False, tran_id=str(payment.id))
    with patch("requests.get", return_value=mock_invalid):
        result = _attempt_completion(payment, {"val_id": "FAKE_VAL_ID"})

    assert result.status != PaymentStatus.SUCCESSFUL
    assert result.completed_at is None
    assert result.payment_date == initiated_at


@pytest.mark.django_db
def test_completed_at_exposed_read_only_in_payment_serializer(
    p0_payment_fixture: dict,
) -> None:
    """Plan fix #12 (serializer part): completed_at is exposed by
    PaymentSerializer, is read-only, and is None before completion."""
    data = p0_payment_fixture
    payment = _initiate_sslcommerz_payment(data)

    assert "completed_at" in PaymentSerializer.Meta.fields
    assert "completed_at" in PaymentSerializer.Meta.read_only_fields
    assert PaymentSerializer(payment).data["completed_at"] is None

    mock_valid = _mock_sslcommerz_validation(valid=True, tran_id=str(payment.id))
    with patch("requests.get", return_value=mock_valid):
        completed = complete_online_payment(payment, {"val_id": "VALID_SSL_9999"})

    assert PaymentSerializer(completed).data["completed_at"] is not None


# ---------------------------------------------------------------------------
# 8. DRAFT invoice handling — documents CURRENT behaviour (P0 #20)
# ---------------------------------------------------------------------------
@pytest.mark.django_db
def test_draft_invoice_counter_payment_current_behaviour(
    p0_payment_fixture: dict,
) -> None:
    """DOCUMENTS CURRENT (BUGGY) BEHAVIOUR — do not "fix" this test by
    editing the assertion in isolation.

    As coded today (analysis §4 P0 #20, §8.2), _settle rejects only
    PAID/CANCELLED invoices and initiate_online_payment checks only
    due_amount > 0, so a DRAFT invoice can be paid and flips to PAID while
    still a draft. This test pins that behaviour so the change is visible.

    WHEN the P0 fix lands (block DRAFT invoices from counter + online
    payment), DELETE this test and ENABLE
    test_draft_invoice_payment_is_rejected_after_fix below.

    Written against the analysis report, NOT against payment_service.py
    (not read in this slice — the service agent owns it). If this test
    fails on the first run, the service may already block DRAFT: flip to
    the rejection test instead of forcing this one green.
    """
    data = p0_payment_fixture
    draft = generate_single_student_invoice(
        student=data["student"],
        session=data["session"],
        invoice_type=InvoiceType.MONTHLY,
        billing_year=2026,
        billing_month=5,
        fee_structure=data["structure"],
        due_date=date(2026, 5, 20),
        as_issued=False,
    )
    assert draft.status == InvoiceStatus.DRAFT
    assert draft.total_payable == Decimal("1200.00")

    payment = record_counter_payment(
        institution=data["inst"],
        collected_by=data["admin_user"],
        student=data["student"],
        amount=Decimal("1200.00"),
        payment_method=PaymentMethod.CASH,
        invoice=draft,
        notes="DRAFT invoice paid at counter (current behaviour)",
    )

    assert payment.status == PaymentStatus.SUCCESSFUL
    draft.refresh_from_db()
    assert draft.status == InvoiceStatus.PAID  # paid while still a draft


@pytest.mark.skip(
    reason=(
        "Desired P0 behaviour (block DRAFT invoices from payment). Enable "
        "once the service fix lands and delete "
        "test_draft_invoice_counter_payment_current_behaviour. Currently "
        "the code settles DRAFT invoices, so this test would fail."
    )
)
@pytest.mark.django_db
def test_draft_invoice_payment_is_rejected_after_fix(p0_payment_fixture: dict) -> None:
    """Desired behaviour (P0 #20): counter and online payment of a DRAFT
    invoice must be rejected and change nothing."""
    data = p0_payment_fixture
    client: APIClient = data["client"]
    client.force_authenticate(user=data["admin_user"])
    draft = generate_single_student_invoice(
        student=data["student"],
        session=data["session"],
        invoice_type=InvoiceType.MONTHLY,
        billing_year=2026,
        billing_month=5,
        fee_structure=data["structure"],
        due_date=date(2026, 5, 20),
        as_issued=False,
    )
    assert draft.status == InvoiceStatus.DRAFT

    resp = client.post(
        "/api/v1/fees/payments/counter/",
        {
            "student_id": str(data["student"].id),
            "invoice_id": str(draft.id),
            "amount": "1200.00",
            "payment_method": "cash",
        },
        format="json",
    )
    assert resp.status_code in (
        status.HTTP_400_BAD_REQUEST,
        status.HTTP_403_FORBIDDEN,
    )
    assert Payment.objects.filter(invoice=draft).count() == 0
    draft.refresh_from_db()
    assert draft.status == InvoiceStatus.DRAFT
    assert draft.due_amount == Decimal("1200.00")


@pytest.mark.skip(
    reason=(
        "Cannot be written faithfully in this slice: the gateway adapter "
        "verify() signatures were not read here (gateways/*.py belongs to "
        "the service/views agent). The same risk is covered indirectly by "
        "the requests-level mocks in test_verify_with_fake_status_* and "
        "test_complete_online_payment_fails_loudly_when_gateway_unreachable. "
        "Un-skip once the adapter verify() signature is known and patch "
        "e.g. apps.fees.gateways.sslcommerz.SSLCommerzAdapter.verify to "
        "return is_valid=False / raise, then assert no settlement."
    )
)
@pytest.mark.django_db
def test_adapter_verify_direct_is_skipped(p0_payment_fixture: dict) -> None:
    """Placeholder: mock adapter verify to raise / return is_valid=False and
    assert complete_online_payment does not settle. See skip reason."""
    raise AssertionError("placeholder — see skip reason")
