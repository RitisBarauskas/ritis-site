"""Lava's public API in process, in the shapes of its specification
(https://gate.lava.top/docs/documentation.yaml, 1.23.8): what the adapter is tested against.

It checks what Lava checks (the key, the fields a request needs, the offer, the currency) and
answers as Lava answers. A test plays the customer and Lava's side through it.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import httpx

from ritis_api.adapters.lava import LavaClient, LavaPaymentProvider
from ritis_api.domain.booking import BookingFormat
from ritis_api.domain.money import Money

API_KEY = "k" * 64
OFFERS = {
    BookingFormat.START: "84f4e31d-fbff-486e-9e57-9c24653ad562",
    BookingFormat.LAUNCH: "f595f3dc-2fcc-403f-a1b5-08e2b9d18a70",
}


@dataclass
class Invoice:
    offer: str
    email: str
    currency: str
    amount: float
    status: str = "NEW"
    charged: float | None = None


@dataclass
class LavaSimulator:
    invoices: dict[str, Invoice] = field(default_factory=dict)
    requests: list[dict[str, Any]] = field(default_factory=list)
    # The next answer instead of the real one: a status and a body.
    next_answer: tuple[int, str] | None = None

    def provider(self) -> LavaPaymentProvider:
        return LavaPaymentProvider(self.client(), OFFERS)

    def client(self, api_key: str = API_KEY) -> LavaClient:
        http = httpx.Client(transport=httpx.MockTransport(self._handle))
        return LavaClient(http, api_key=api_key, base_url="https://gate.lava.test")

    # --- Lava's side and the customer's -------------------------------------------------

    def start(self, invoice_id: str) -> None:
        self.invoices[invoice_id].status = "IN_PROGRESS"

    def approve(self, invoice_id: str, charged: Money | None = None) -> None:
        invoice = self.invoices[invoice_id]
        invoice.status = "COMPLETED"
        invoice.charged = (
            float(Decimal(charged.amount_minor) / 100) if charged is not None else invoice.amount
        )

    def decline(self, invoice_id: str) -> None:
        self.invoices[invoice_id].status = "FAILED"

    # --- the API ---------------------------------------------------------------------

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if self.next_answer is not None:
            status, body = self.next_answer
            self.next_answer = None
            return httpx.Response(status, text=body)
        if request.headers.get("X-Api-Key") != API_KEY:
            return _error(401, "Unauthorized")
        path = request.url.path
        if request.method == "POST" and path == "/api/v3/invoice":
            return self._create(json.loads(request.content))
        if request.method == "GET" and path.startswith("/api/v2/invoices/"):
            return self._read(path.removeprefix("/api/v2/invoices/"))
        return _error(404, "Not found")

    def _create(self, body: dict[str, Any]) -> httpx.Response:
        self.requests.append(body)
        if not isinstance(body.get("email"), str):
            # As Lava answers: the field named, and the request echoed in the text.
            return _error(400, f"missing email in {json.dumps(body)}", details={"email": "null"})
        if body.get("offerId") not in OFFERS.values():
            return _error(404, "Offer not found")
        if body.get("currency") not in {"RUB", "USD", "EUR"}:
            return _error(400, "Unknown currency", details={"currency": "invalid"})
        invoice_id = str(uuid.uuid4())
        self.invoices[invoice_id] = Invoice(
            body["offerId"], body["email"], body["currency"], body["amount"]
        )
        return httpx.Response(
            201,
            json={
                "id": invoice_id,
                "status": "new",
                "amountTotal": {"currency": body["currency"], "amount": int(body["amount"])},
                "paymentUrl": f"https://app.lava.top/products/checkout/{invoice_id}",
            },
        )

    def _read(self, invoice_id: str) -> httpx.Response:
        invoice = self.invoices.get(invoice_id)
        if invoice is None:
            return _error(404, "Contract not found")
        receipt = None
        if invoice.status == "COMPLETED":
            fee = round((invoice.charged or 0) * 0.08, 2)
            receipt = {"amount": invoice.charged, "currency": invoice.currency, "fee": fee}
        return httpx.Response(
            200,
            json={
                "id": invoice_id,
                "type": "INVOICE",
                "datetime": "2026-12-09T10:00:00Z",
                "status": invoice.status,
                "receipt": receipt,
                "buyer": {"email": invoice.email},
                "product": {"name": "Технический старт", "offer": "Технический старт"},
            },
        )


def _error(status: int, text: str, *, details: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(
        status,
        json={"error": text, "details": details or {}, "timestamp": "2026-12-09T10:00:00Z"},
    )
