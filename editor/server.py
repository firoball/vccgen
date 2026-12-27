"""Local web server of vccedit. It only listens on the loopback interface."""
import json
import secrets
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

from . import checks, files
from .extract import grammar_from_configuration
from .files import FileError
from .project import Project, ProjectError, code_to_editor, write_file
from .regex import scan

UI = Path(__file__).resolve().parent / "ui"
FILES = {"/app.js": "text/javascript", "/style.css": "text/css"}
MAX_BODY = 4 * 1024 * 1024


def state(project, baseline):
    grammar = project.grammar
    lines = {r.key: r for r in grammar.rules}
    tokens = [{
        "name": e.key,
        "status": "linked" if e.data else "new",
        "pattern": e.data["value"] if e.data else "",
        "default": project.default_pattern(e.key),
        "literal": grammar.literal_text.get(e.key),
        "spelled": grammar.spelled.get(e.key, e.key),
    } for e in project.tokens]
    rules = [{
        "lhs": e.key[0],
        "symbols": e.key[1],
        "written": lines[e.key].written,
        "line": lines[e.key].line,
        "status": "linked" if e.data else "new",
        "code": code_to_editor(e.data["code"]) if e.data else "",
    } for e in project.rules]
    return {
        "version": project.version,
        "files": [str(project.grammar_path), str(project.xml_path)],
        "start": grammar.start,
        "nonterminals": grammar.nonterminals,
        "comments": grammar.comments,
        "text": project.text,
        "globalCode": project.global_code,
        "tokens": tokens,
        "rules": rules,
        "orphanTokens": [{"name": e.key, "pattern": e.data.get("value", "")} for e in project.orphan_tokens],
        "orphanRules": [{"lhs": e.key[0], "symbols": e.key[1], "code": code_to_editor(e.data["code"])}
                        for e in project.orphan_rules],
        "suggestions": project.suggestions(),
        "order": project.order_changes(baseline),
        "log": str(project.log_path),
        "problems": checks.check(project),
    }


def rule_key(value):
    return value[0], tuple(value[1])


def entry_key(kind, value):
    return rule_key(value) if kind == "rule" else value


class Editor:
    def __init__(self, grammar_path, xml_path, config_path):
        self.paths = Path(grammar_path).resolve(), Path(xml_path).resolve()
        self.config_path = config_path
        self.lock = Lock()
        self.baseline = None            # grammar order before an edit, until the user decides

    def load(self, text=None):
        return Project(*self.paths, create=True, text=text)

    def state(self):
        project = self.load()
        if not project.order_changes(self.baseline):
            self.baseline = None
        result = state(project, self.baseline)
        result["canExtract"] = not project.grammar_path.exists() and bool(project.stored_rules)
        return result

    def switch(self, paths):
        Project(*paths, create=True)    # fails before switching if the files cannot be read
        self.paths, self.baseline = paths, None

    def save_as(self, project, body):
        """Copies grammar and configuration and continues with the copies."""
        grammar, xml = files.project_paths(body["grammar"], body["xml"])
        existing = [str(new) for new, old in zip((grammar, xml), self.paths) if new.exists() and new != old]
        if existing and not body.get("overwrite"):
            return {"exists": existing}
        text = body.get("text")
        data = project.grammar_path.read_bytes() if project.grammar_path.exists() else b""
        if text is not None:
            text = text.replace("\r\n", "\n")
            data = (text.replace("\n", "\r\n") if b"\r\n" in data else text).encode("utf-8")
        configuration = project.xml_path.read_bytes() if project.xml_path.exists() else None
        write_file(grammar, data)
        if configuration is not None:
            write_file(xml, configuration)
        elif xml.exists():
            xml.unlink()
        self.switch((grammar, xml))
        return self.state()

    def handle(self, action, body):
        with self.lock:
            if action == "browse":
                return files.browse(body["directory"])
            if action == "open":
                grammar, xml = files.project_paths(body["grammar"], body["xml"])
                if not grammar.exists() and not xml.exists():
                    raise FileError(f"neither {grammar} nor {xml} exists")
                self.switch((grammar, xml))
                return self.state()
            if action == "new":
                grammar, xml = files.project_paths(body["grammar"], body["xml"])
                for path in (grammar, xml):
                    if path.exists():
                        raise FileError(f"{path} exists already, use Open or another name")
                write_file(grammar, b"")
                self.switch((grammar, xml))
                return self.state()

            project = self.load()
            if action == "lint":
                return {"problems": checks.check_grammar(self.load(body["text"]))}
            if action == "test":
                tokens = [(e.key, body.get("patterns", {}).get(e.key) or (e.data or {}).get("value", ""))
                          for e in project.tokens]
                found, stopped = scan(tokens, body["text"], body.get("ignoreCase", False))
                return {"tokens": found, "stopped": stopped}
            if action == "integrity":
                if body.get("text") is not None:
                    project = self.load(body["text"])
                found, report = checks.integrity(project, self.config_path)
                return {"version": project.version, "problems": found, "conflicts": report}

            if body.get("version") != project.version:
                raise Conflict("The files changed on disk. The view has been reloaded, please repeat the change.")
            if action == "extract":
                if project.grammar_path.exists():
                    raise FileError(f"{project.grammar_path} exists already")
                write_file(project.grammar_path,
                           grammar_from_configuration(project.xml_path).encode("utf-8"))
                self.baseline = None
                return self.state()
            if action == "save-as":
                return self.save_as(project, body)
            if action == "grammar":
                text = body["text"].replace("\r\n", "\n")
                if project.grammar_path.exists() and b"\r\n" in project.grammar_path.read_bytes():
                    text = text.replace("\n", "\r\n")
                before = [r.key for r in project.grammar.rules]
                write_file(project.grammar_path, text.encode("utf-8"))
                if self.baseline is None and before:
                    self.baseline = before
                return self.state()

            if action == "code":
                project.set_code(rule_key(body["rule"]), body["code"])
            elif action == "token":
                project.set_token(body["name"], body["pattern"], body.get("before"))
            elif action == "move":
                project.move_token(body["name"], body["before"])
            elif action == "move-rules":
                project.move_rules(body["lhs"], body["before"])
            elif action == "move-alternative":
                before = body["before"]
                project.move_alternative(rule_key(body["rule"]), before and rule_key(before))
            elif action == "defaults":
                project.generate_defaults()
            elif action == "global":
                project.set_global_code(body["code"])
            elif action == "reassign":
                kind = body["kind"]
                project.reassign(kind, entry_key(kind, body["orphan"]), entry_key(kind, body["target"]))
            elif action == "delete":
                project.delete_orphan(body["kind"], entry_key(body["kind"], body["orphan"]))
            elif action == "order":
                if body["choice"] == "adopt":
                    project.adopt_order(self.baseline)
                    project.save()
                self.baseline = None
                return self.state()
            else:
                raise ProjectError(f"unknown action {action}")
            project.save()
            return self.state()


class Conflict(ProjectError):
    pass


def handler_class(editor, token, port):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, content, kind="application/json"):
            data = content if isinstance(content, bytes) else json.dumps(content).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'self'")
            self.end_headers()
            self.wfile.write(data)

        def allowed(self, api):
            # the host check and the token keep other web pages from using the editor
            if self.headers.get("Host") not in hosts:
                self.reply(403, {"error": "forbidden host"})
            elif api and not secrets.compare_digest(self.headers.get("X-Token", ""), token):
                self.reply(403, {"error": "The editor was restarted, reload the page."})
            else:
                return True
            return False

        def do_GET(self):
            if self.path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            api = self.path == "/api/state"
            if not self.allowed(api):
                return
            try:
                if api:
                    with editor.lock:
                        self.reply(200, editor.state())
                elif self.path == "/":
                    page = (UI / "index.html").read_text(encoding="utf-8").replace("{token}", token)
                    self.reply(200, page.encode(), "text/html")
                elif self.path in FILES:
                    self.reply(200, (UI / self.path[1:]).read_bytes(), FILES[self.path])
                else:
                    self.reply(404, {"error": "not found"})
            except (ProjectError, FileError, OSError) as error:
                self.reply(400, {"error": str(error)})

        def do_POST(self):
            if not self.allowed(True):
                return
            try:
                length = int(self.headers.get("Content-Length", 0))
                if not 0 <= length <= MAX_BODY:
                    raise ProjectError("request too large")
                body = json.loads(self.rfile.read(length) or b"{}")
                self.reply(200, editor.handle(self.path.rsplit("/", 1)[-1], body))
            except Conflict as error:
                self.reply(409, {"error": str(error)})
            except (ProjectError, FileError, OSError) as error:
                self.reply(400, {"error": str(error)})
            except ValueError as error:
                self.reply(400, {"error": str(error)})
            except (KeyError, TypeError, IndexError) as error:
                self.reply(400, {"error": f"invalid request: {error!r}"})

    return Handler


class Server(ThreadingHTTPServer):
    # on Windows, address reuse would let a second editor bind the same port
    allow_reuse_address = sys.platform != "win32"


def serve(grammar_path, xml_path, config_path, port, open_browser):
    token = secrets.token_hex(16)
    editor = Editor(grammar_path, xml_path, config_path)
    try:
        server = Server(("127.0.0.1", port), handler_class(editor, token, port))
    except OSError as error:
        raise ProjectError(f"cannot use port {port}: {error}")
    address = f"http://127.0.0.1:{port}/"
    print(f"vccedit running at {address} (stop with Ctrl+C)", flush=True)
    if open_browser:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
