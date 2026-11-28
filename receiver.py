import asyncio
from fastapi import FastAPI, Request, HTTPException
app = FastAPI()

@app.get("/")
def read_root():
    return {"hello": "World 2"}



@app.post("/webhooks/study-events")
async def receive_study_event(request: Request, mode: str = "success"):
    event = await request.json()
    print(f"Received event: {event}")
    if mode == "fail":
        raise HTTPException(status_code=500, detail="Simulated failure")
    if mode == "slow":
        await asyncio.sleep(10)
    
    return {"message": "webhook received"}