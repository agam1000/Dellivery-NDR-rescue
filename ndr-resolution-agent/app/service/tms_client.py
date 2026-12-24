import httpx

class TMSClient:
    def __init__(self, base_url: str, api_key: str):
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
        response = self.client.get(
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
        
