import asyncio
import hashlib, hmac, os, time
from dotenv import load_dotenv
from fastapi import FastAPI, Request, HTTPException

load_dotenv()
SECRET_KEY = os.environ["WEBHOOK_SECRET"]
app = FastAPI()

@app.get("/")
def read_root():
    return {"hello": "World 2"}

@app.post("/webhooks/study-events")
async def receive_study_event(request: Request, mode: str = "success"):
    # raw bytes of the body
    body_bytes = await request.body()

    # read the headers
    timestamp = request.headers.get("X-Webhook-Timestamp")
    signature = request.headers.get("X-Webhook-Signature")

    if timestamp is None or signature is None:
        raise HTTPException(status_code=401, detail="Missing required headers")

    # reject the old or future requests: Replay protection
    if abs(time.time() - int(timestamp)) > 300:
        raise HTTPException(status_code=401, detail="Timestamp is too old")

    # recompute fingerprint
    message = f"{timestamp}.".encode() + body_bytes
    expected = "sha256=" + hmac.new(SECRET_KEY.encode(), message, hashlib.sha256).hexdigest()

    # compare signature
    if not hmac.compare_digest(signature, expected):
        raise HTTPException(status_code=401, detail="Invalid signature")

    # now we know the request is authentic, so we can read the JSON body and process it 
    event = await request.json()
    print(f"Received event: {event}")
    if mode == "fail":
        raise HTTPException(status_code=500, detail="Simulated failure")
    if mode == "slow":
        await asyncio.sleep(10)
    
    return {"message": "webhook received"}