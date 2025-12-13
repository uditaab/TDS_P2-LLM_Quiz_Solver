import os
import re
import json
import time
import asyncio
from typing import Dict

import httpx
from fastapi import FastAPI, Request, HTTPException

from ai_client import ask_openai

app = FastAPI()

STUDENT_SECRET = os.getenv("STUDENT_SECRET")
STUDENT_EMAIL = os.getenv("STUDENT_EMAIL")

# Evaluation constants
EVAL_API = "https://tds-llm-analysis.s-anand.net/submit"
EVAL_URL = "https://tds-llm-analysis.s-anand.net/project2"


# ---------------------------
# Helpers
# ---------------------------

async def fetch_html(url: str) -> str:
    print(f"[FETCH] Fetching HTML from: {url}")
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.get(url)
        r.raise_for_status()
        print(f"[FETCH] HTML fetched successfully ({len(r.text)} bytes)")
        return r.text


def extract_body(html: str) -> str:
    print("[PARSE] Extracting <body> from HTML")
    m = re.search(r"<body[^>]*>(.*?)</body>", html, flags=re.DOTALL | re.IGNORECASE)
    return m.group(1) if m else html


def extract_submit_url(body_html: str) -> str:
    print("[PARSE] Extracting submit URL from body")
    m = re.search(r'url=([^\"]+)', body_html)
    if not m:
        raise ValueError("Submit URL not found in HTML body.")
    print(f"[PARSE] Submit URL found: {m.group(1)}")
    return m.group(1)


async def post_answer(url: str, payload: dict) -> Dict:
    print(f"[SUBMIT] Posting answer to: {url}")
    print(f"[SUBMIT] Payload: {payload}")
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(url, json=payload)
        r.raise_for_status()
        resp = r.json()
        print(f"[SUBMIT] Response received: {resp}")
        return resp


# ---------------------------
# Startup hook
# ---------------------------

@app.on_event("startup")
async def initial_submission():
    print("[STARTUP] API is starting up")

    if not STUDENT_EMAIL or not STUDENT_SECRET:
        print("[STARTUP] Skipped initial submission (missing email or secret)")
        return

    payload = {
        "email": STUDENT_EMAIL,
        "secret": STUDENT_SECRET,
        "url": EVAL_URL,
        "answer": 1
    }

    print("[STARTUP] Sending initial submission:")
    print(payload)

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(EVAL_API, json=payload)
            resp.raise_for_status()
            print("[STARTUP] Initial submission response:", resp.json())
            solve(resp.json())
    except Exception as e:
        print("[STARTUP] Initial submission failed:", str(e))


# ---------------------------
# Main solver logic
# ---------------------------

async def solve_quiz(payload: dict):
    print(f"[SOLVER] Starting solver with payload: {payload}")

    start = time.time()
    url = payload["url"]
    attempts = 0

    email = payload["email"]
    secret = payload["secret"]

    while True:
        if time.time() - start > 180:
            print("[TIMEOUT] Solver exceeded 3 minutes")
            return {"correct": False, "reason": "Timeout exceeded 3 minutes."}

        print(f"[SOLVER] Current quiz URL: {url}")
        print(f"[SOLVER] Attempt number: {attempts + 1}")

        raw_html = await fetch_html(url)
        body_html = extract_body(raw_html)
        submit_url = extract_submit_url(body_html)

        # Ask AI
        if attempts == 0:
            print("[AI] Generating first answer")
            answer_raw = await ask_openai(body_html)
        else:
            print("[AI] Regenerating answer using reason")
            answer_raw = await ask_openai(
                body_html,
                prev_answer=answer,
                reason=reason
            )

        print(f"[AI] Raw AI response: {answer_raw}")

        # Parse answer
        try:
            answer = json.loads(answer_raw)
        except:
            try:
                answer = float(answer_raw.strip())
            except:
                answer = answer_raw.strip()

        print(f"[AI] Parsed answer: {answer}")

        attempts += 1

        submit_payload = {
            "email": email,
            "secret": secret,
            "url": url,
            "answer": answer
        }

        response = await post_answer(submit_url, submit_payload)

        correct = response.get("correct", False)
        reason = response.get("reason")
        next_url = response.get("url")

        if correct:
            print("[RESULT] Answer is CORRECT")
            if next_url:
                print(f"[RESULT] Moving to next quiz URL: {next_url}")
                url = next_url
                attempts = 0
                continue
            print("[RESULT] Quiz finished successfully")
            return response

        print("[RESULT] Answer is INCORRECT")
        print(f"[RESULT] Reason: {reason}")
        print(f"[RESULT] Next URL (if any): {next_url}")

        if attempts == 1 and reason:
            print("[RETRY] Retrying same quiz using reason")
            continue

        if attempts >= 2:
            if next_url:
                print("[SKIP] Skipping to next quiz URL")
                url = next_url
                attempts = 0
                continue
            print("[END] No more retries or URLs available")
            return response


# ---------------------------
# FastAPI endpoint
# ---------------------------

@app.post("/solve")
async def solve(request: Request):
    print("[API] /solve endpoint hit")

    try:
        body = await request.json()
    except:
        print("[API] Invalid JSON received")
        raise HTTPException(status_code=400, detail="Invalid JSON")

    if not isinstance(body, dict):
        print("[API] JSON is not an object")
        raise HTTPException(status_code=400, detail="Invalid JSON")

    for field in ("email", "secret", "url"):
        if field not in body:
            print(f"[API] Missing field: {field}")
            raise HTTPException(
                status_code=400,
                detail=f"Missing field: {field}"
            )

    if body["secret"] != STUDENT_SECRET:
        print("[API] Invalid secret provided")
        raise HTTPException(status_code=403, detail="Invalid secret")

    print("[API] Payload validated, starting solver")
    return await solve_quiz(body)
