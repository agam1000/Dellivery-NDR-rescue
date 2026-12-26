import httpx
import time
from app.service.rate_limiter import RateLimiter

class UncertainWriteError(Exception):
    def __init__(self, message, idempotency_key):
        super().__init__(message)
        self.idempotency_key = idempotency_key

class TMSClient:
    def __init__(self, base_url: str, api_key: str):
        self.rate_limiter = RateLimiter()
        self.base_url = base_url
        self.api_key = api_key
        self.client = httpx.Client(
            base_url=base_url,
            headers={
                "Authorization": f"Bearer {api_key}"
            },
            timeout=10.0,
        )
        

    def get_shipment(self, awb: str):
        try:
            response = self.client.get(f"/v1/shipments/{awb}")
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as e:
            print(f"Error code: {e.response.status_code}")   
            raise   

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

        while page is not None:
            response = self.get_ndrs(status=status, page=page, per_page=per_page)

            if not isinstance(response, dict):
                raise ValueError("Expected a dictionary response from the NDR API")

            
            records = response.get("data")

            if not isinstance(records, list):
                raise ValueError("NDR response does not contain a list of records")

            all_ndrs.extend(records)
            page = response.get("next_page")

        return all_ndrs

# to handle 500s and 429
    def _request_with_retry(self, method, url, **kwargs):
        max_attempts = 3

        for attempt in range(max_attempts):
            try:
                self.rate_limiter.wait()
                response = self.client.request(method, url, **kwargs)

                if response.status_code == 429:
                    if attempt == max_attempts - 1:
                        response.raise_for_status()

                    retry_after = response.headers.get("Retry-After")
                    wait_time = (
                        float(retry_after)
                        if retry_after
                        else 2 ** attempt
                    )

                    time.sleep(wait_time)
                    continue

                if response.status_code in (500, 502, 503, 504):
                    if attempt == max_attempts - 1:
                        response.raise_for_status()

                    time.sleep(2 ** attempt)
                    continue

                response.raise_for_status()
                return response

            except (httpx.TimeoutException, httpx.TransportError):
                if attempt == max_attempts - 1:
                    raise

                time.sleep(2 ** attempt)

    def _write_request(self, method, url, idempotency_key, **kwargs):
        headers = dict(kwargs.pop("headers", {}) or {})
        headers["Idempotency-Key"] = idempotency_key

        self.rate_limiter.wait()

        try:
            response = self.client.request(
                method,
                url,
                headers=headers,
                **kwargs
            )

        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise UncertainWriteError(
                "Write outcome is unknown. Reconciliation required.",
                idempotency_key
            ) from exc

        if response.status_code >= 500:
            raise UncertainWriteError(
                f"TMS returned {response.status_code}. Reconciliation required.",
                idempotency_key
            )

        response.raise_for_status()

        if response.status_code == 204 or not response.content:
            return None

        return response.json()

    
    def schedule_reattempt(self, awb: str, payload: dict, idempotency_key: str):
        return self._write_request(
            "POST",
            f"/v1/shipments/{awb}/reattempt",
            idempotency_key=idempotency_key,
            json=payload
        )


    def update_address(self, awb: str, payload: dict, idempotency_key: str):
        return self._write_request(
            "POST",
            f"/v1/shipments/{awb}/address",
            idempotency_key=idempotency_key,
            json=payload
        )


    def update_payment_mode(self, awb: str, payload: dict, idempotency_key: str):
        return self._write_request(
            "POST",
            f"/v1/shipments/{awb}/payment-mode",
            idempotency_key=idempotency_key,
            json=payload
        )


    def confirm_rto(self, awb: str, payload: dict, idempotency_key: str):
        return self._write_request(
            "POST",
            f"/v1/shipments/{awb}/rto",
            idempotency_key=idempotency_key,
            json=payload
        )


    def opt_out(self, awb: str, payload: dict, idempotency_key: str):
        return self._write_request(
            "POST",
            f"/v1/shipments/{awb}/opt-out",
            idempotency_key=idempotency_key,
            json=payload
        )


    def check_pincode(self, pincode: str):
        response = self._request_with_retry(
            "GET",
            f"/v1/pincodes/{pincode}"
        )

        response.raise_for_status()
        return response.json()

