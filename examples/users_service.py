"""The reference service: the framework spelling a coding agent knows from FastAPI."""

from dataclasses import dataclass
from typing import Annotated

from pyscriptc.service import App, serve


def Field(ge: int = 0, le: int = 0, min_length: int = 0, pattern: str = "") -> int:
    return 0


@dataclass
class UserIn:
    name: Annotated[str, Field(min_length=1)]
    age: Annotated[int, Field(ge=0, le=150)]
    zipcode: Annotated[str, Field(pattern=r"^[0-9]{5}$")]


@dataclass
class User:
    id: int
    name: str
    age: int
    zipcode: str


app = App()


def cors(method: str, path: str) -> dict[str, str]:
    h: dict[str, str] = {}
    h["Access-Control-Allow-Origin"] = "*"
    return h


def auth(method: str, path: str) -> int:
    if path.startswith("/admin"):
        return 403
    return 0


app.use(cors)
app.use(auth)


@app.get("/health")
def health() -> str:
    return '{"status":"ok"}'


@app.get("/users/{id}")
def get_user(id: int, verbose: int = 0) -> User:
    return User(id=id, name="ada", age=36, zipcode="10001")


@app.post("/users", status_code=201)
def create_user(body: UserIn) -> User:
    return User(id=1, name=body.name, age=body.age, zipcode=body.zipcode)


@app.post("/webhook", status_code=202)
def webhook(payload: bytes) -> str:
    return '{"received":' + str(len(payload)) + "}"


serve(app, host="127.0.0.1", port=8487)
