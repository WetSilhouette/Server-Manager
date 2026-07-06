from fastapi import FastAPI
import cowsay

app = FastAPI(title="Minecraft Server Manager", description="A FastAPI application to manage Minecraft servers.", version="1.0.0")

@app.get("/")
async def read_root():
    return {"Hello": "World"}

@app.get("/start")
async def start():
    return {f"status": cowsay.cow("Hello, welcome to the FastAPI application!")}

@app.get("/health")
async def health():
    return {"status": "healthy"}

cowsay.cow("FastAPI is running!")