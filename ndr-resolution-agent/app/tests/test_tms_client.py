from app.service.tms_client import TMSClient

with open("app/API_KEY.txt",'r') as file:
    api_key = file.read().strip()


client = TMSClient("https://d2fx6o52qv8n2b.cloudfront.net",api_key)
ndrs = client.get_ndrs();

print("Total records:", len(ndrs["data"]))
print("Next page:", ndrs["next_page"])
shipment = client.get_shipment("DLV97FF100000")
print(shipment)