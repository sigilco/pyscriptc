import json
import os
import urllib.request
from dataclasses import dataclass

from pyscriptc.service import App, serve
from pyscriptc import typed_loads


@dataclass
class AskIn:
    prompt: str


@dataclass
class Message:
    role: str
    content: str


@dataclass
class Choice:
    index: int
    message: Message


@dataclass
class ChatResponse:
    id: str
    choices: list[Choice]


app = App()


def call_llm(prompt: str) -> str:
    key: str = os.environ.get("CAUCE_AI_API_KEY") or ""
    base: str = os.environ.get("CAUCE_AI_BASE_URL") or ""
    payload: str = (
        '{"model":"openai/gpt-4o-mini","messages":[{"role":"user","content":"' + prompt + '"}],"max_tokens":30}'
    )
    req = urllib.request.Request(
        base + "/chat/completions",
        data=payload.encode("utf-8"),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        method="POST",
    )
    r: urllib.request.HTTPResponse = urllib.request.urlopen(req)
    resp = typed_loads(ChatResponse, r.read().decode("utf-8"))
    return resp.choices[0].message.content


@app.post("/ask", status_code=200)
def ask(body: AskIn) -> str:
    answer: str = call_llm(body.prompt)
    return '{"answer":"' + answer + '"}'


serve(app, host="127.0.0.1", port=8511)
