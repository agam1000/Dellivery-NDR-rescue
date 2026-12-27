import httpx
import time
from app.service.rate_limiter import RateLimiter
from .idempotency_store import IdempotencyStore
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime


class UncertainWriteError(Exception):
    def __init__(self, message, idempotency_key):
        super().__init__(message)
        self.idempotency_key = idempotency_key


class OperationAlreadyProcessedError(Exception):
    pass


class UncertainWriteError(Exception):
    def __init__(self, message, idempotency_key):
        super().__init__(message)
        self.idempotency_key = idempotency_key


class TMSClient:
    def __init__(self, base_url: str, api_key: str):
        self.rate_limiter = RateLimiter()
        self.idempotency_store = IdempotencyStore()
        self.base_url = base_url
        self.api_key = api_key
        self.client = httpx.Client(
            base_url=base_url,
            headers={
                "Authorization": f"Bearer {api_key}"
            },
            timeout=10.0,
        )
        

    def recover_stale_operations(self, stale_after_seconds=120):
        return self.idempotency_store.mark_stale_pending_as_uncertain(
            stale_after_seconds=stale_after_seconds
        )


    def get_shipment(self, awb: str):
        response = self._request_with_retry(
            "GET",
            f"/v1/shipments/{awb}"
        )
        return response.json()

    def get_ndrs(self,status:str = "open", page:int = 1, per_page:int = 50)->dict:
        response = self._request_with_retry(
            "GET",
            "/v1/ndr",
            params = {
                "status" : status,
                "page" : page,
                "per_page" : per_page 
            }
        )

        response.raise_for_status()
        data = response.json()

        return data

    def get_all_ndrs(self, status: str = "open", per_page: int = 50) -> list:
        all_ndrs = []
        page = 1

        while True:
            response = self.get_ndrs(
                status=status,
                page=page,
                per_page=per_page
            )

            if isinstance(response, dict):
                records = response.get("data", [])
                next_page = response.get("next_page")
            else:
                records = response
                next_page = None

            all_ndrs.extend(records)

            if not next_page:
                break

            page = next_page

        return all_ndrs

# to handle 500s and 429
    def _request_with_retry(self, method, url, **kwargs):
        if method.upper() != "GET":
            raise ValueError(
                "_request_with_retry only supports GET requests. "
                "Use _write_request for write operations."
            )

        max_attempts = 3

        for attempt in range(max_attempts):

            try:
                self.rate_limiter.wait()

                response = self.client.request(
                    method,
                    url,
                    **kwargs
                )

                # Rate limit exceeded
                if response.status_code == 429:

                    if attempt == max_attempts - 1:
                        response.raise_for_status()

                    sleep_for = self._get_retry_delay(response)
                    time.sleep(sleep_for)
                    continue

                # Temporary server errors
                if response.status_code in (
                    500, 502, 503, 504
                ):

                    if attempt == max_attempts - 1:
                        response.raise_for_status()

                    time.sleep(2 ** attempt)
                    continue

                response.raise_for_status()
                return response

            except (
                httpx.TimeoutException,
                httpx.TransportError
            ):

                if attempt == max_attempts - 1:
                    raise

                time.sleep(2 ** attempt)
    def _write_request(self, method, url, operation_id, action, **kwargs):

        operation = self.idempotency_store.prepare(
            operation_id,
            action
        )

        key = operation["idempotency_key"]
        status = operation["status"]

        if not operation["is_new"]:
            if status == "CONFIRMED":
                raise OperationAlreadyProcessedError(
                    "This operation has already succeeded."
                )

            if status == "FAILED":
                raise OperationAlreadyProcessedError(
                    "This operation previously failed. Create a new operation "
                    "only after reviewing the failure."
                )

            raise UncertainWriteError(
                f"Operation is {status}. Reconciliation required.",
                key
            )

        headers = dict(kwargs.pop("headers", {}) or {})
        headers["Idempotency-Key"] = key

        self.rate_limiter.wait()

        try:
            response = self.client.request(
                method,
                url,
                headers=headers,
                **kwargs
            )

            if response.status_code >= 500:
                raise UncertainWriteError(
                    "TMS returned a server error. Reconciliation required.",
                    key
                )

            response.raise_for_status()

            result = (
                None
                if response.status_code == 204 or not response.content
                else response.json()
            )

            self.idempotency_store.update_status(
                operation_id,
                "CONFIRMED"
            )

            return result

        except (httpx.TimeoutException, httpx.TransportError) as exc:
            self.idempotency_store.update_status(
                operation_id,
                "UNCERTAIN"
            )

            raise UncertainWriteError(
                "Write outcome unknown. Reconciliation required.",
                key
            ) from exc

        except UncertainWriteError:
            self.idempotency_store.update_status(
                operation_id,
                "UNCERTAIN"
            )
            raise

        except httpx.HTTPStatusError:
            self.idempotency_store.update_status(
                operation_id,
                "FAILED"
            )
            raise

    
    def schedule_reattempt(self, awb, payload, operation_id):
        return self._write_request(
            "POST",
            f"/v1/shipments/{awb}/reattempt",
            operation_id=operation_id,
            action="schedule_reattempt",
            json=payload
        )


    def update_address(self, awb, payload, operation_id):
        return self._write_request(
            "POST",
            f"/v1/shipments/{awb}/address",
            operation_id=operation_id,
            action="update_address",
            json=payload
        )


    def update_payment_mode(self, awb, payload, operation_id):
        return self._write_request(
            "POST",
            f"/v1/shipments/{awb}/payment-mode",
            operation_id=operation_id,
            action="update_payment_mode",
            json=payload
        )


    def confirm_rto(self, awb, payload, operation_id):
        return self._write_request(
            "POST",
            f"/v1/shipments/{awb}/rto",
            operation_id=operation_id,
            action="confirm_rto",
            json=payload
        )


    def opt_out(self, awb, payload, operation_id):
        return self._write_request(
            "POST",
            f"/v1/shipments/{awb}/opt-out",
            operation_id=operation_id,
            action="opt_out",
            json=payload
        )


    def check_pincode(self, pincode: str):
        response = self._request_with_retry(
            "GET",
            f"/v1/pincodes/{pincode}"
        )

        response.raise_for_status()
        return response.json()


    def _get_retry_delay(self, response):
        retry_after = response.headers.get("Retry-After")

        if not retry_after:
            return 1

        try:
            return max(0, float(retry_after))

        except ValueError:
            try:
                retry_time = parsedate_to_datetime(retry_after)

                if retry_time.tzinfo is None:
                    retry_time = retry_time.replace(tzinfo=timezone.utc)

                return max(
                    0,
                    (retry_time - datetime.now(timezone.utc)).total_seconds()
                )

            except (ValueError, TypeError, OverflowError):
                return 1
