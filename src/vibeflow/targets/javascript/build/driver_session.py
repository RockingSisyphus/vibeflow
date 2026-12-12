"""JSONL compiler processes and isolated, per-command analysis scopes."""
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from importlib.resources import as_file, files
import json
from queue import Queue, Empty
import subprocess
import tempfile
from threading import Lock, Thread

from vibeflow.targets.javascript.build.cleanup import finish_cleanup


_development = ContextVar("vibeflow_javascript_development", default=None)
_current = ContextVar("vibeflow_javascript_driver_scope", default=None)


class DriverSession:
    def __init__(self, node_command):
        from vibeflow.targets.javascript.resources import materialized_resources
        self.stack=ExitStack()
        resources=self.stack.enter_context(materialized_resources())
        self.resources=resources
        from vibeflow.targets.javascript.resources.identity import FrameworkResources
        self.framework_resources=FrameworkResources(resources)
        self.stderr=self.stack.enter_context(tempfile.TemporaryFile(mode="w+t",encoding="utf-8"))
        try:
            self.process=subprocess.Popen([node_command,str(resources/"toolchain_driver.mjs"),"--session"],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.stderr,text=True,encoding="utf-8",bufsize=1)
        except Exception as error:
            self.stack.close()
            if isinstance(error,FileNotFoundError):
                from vibeflow.targets.javascript.build.toolchain import AotToolchainError
                raise AotToolchainError("VF_TOOLCHAIN_MISSING",f"Node.js executable was not found: {node_command}") from error
            raise
        self.responses=Queue()
        def read():
            try:
                for line in self.process.stdout:self.responses.put(line)
            except (OSError,ValueError):pass
            finally:self.responses.put("")
        self.reader=Thread(target=read,daemon=True);self.reader.start()

    def request(self, payload):
        from vibeflow.targets.javascript.build.toolchain import AotToolchainError
        self.process.stdin.write(json.dumps(dict(payload),ensure_ascii=False,allow_nan=False)+"\n")
        self.process.stdin.flush()
        try:line=self.responses.get(timeout=180)
        except Empty as error:
            raise AotToolchainError("VF_TOOLCHAIN_TIMEOUT","JavaScript analysis driver timed out") from error
        if not line:
            self.stderr.seek(0)
            raise AotToolchainError("VF_PROTOCOL","JavaScript analysis driver exited: "+self.stderr.read())
        try:return self.framework_resources.annotate_analysis(json.loads(line))
        except ValueError as error:
            raise AotToolchainError("VF_PROTOCOL","JavaScript analysis driver returned invalid JSON") from error

    def close(self):
        errors=[]
        def release(action):
            try:action()
            except Exception as error:errors.append(error)
        try:
            release(self.process.stdin.close)
            try:self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                release(self.process.terminate)
                try:self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    release(self.process.kill)
                    release(lambda:self.process.wait(timeout=5))
            except Exception as error:errors.append(error)
        finally:
            release(lambda:self.reader.join(timeout=1))
            release(self.process.stdout.close)
            release(self.stack.close)
        finish_cleanup(None,errors)


class _DriverPool:
    """Own idle processes only while the development session is open."""

    def __init__(self):
        self._idle = {}
        self._lock = Lock()

    def borrow(self, command):
        with self._lock:
            return self._idle.pop(command, None) if self._idle is not None else None

    def accept(self, command, driver):
        with self._lock:
            if self._idle is None or command in self._idle:
                return False
            self._idle[command] = driver
            return True

    def close(self):
        # A copied context may outlive its creator. Detach before waiting on Node.
        with self._lock:
            idle, self._idle = self._idle, None
        return _close_drivers(idle.values())


class DriverScope:
    def __init__(self):
        self.drivers = {}
        self.rule_sessions = {}
        self.stack = ExitStack()
        self._package_files = {}
        self._token = None

    def package_file(self, package, resource):
        """Keep selected package resources available to the checker and bundler."""
        key = (package, resource)
        if key not in self._package_files:
            entry = files(package).joinpath(resource)
            if not entry.is_file():
                raise FileNotFoundError(f"{package}:{resource}")
            self._package_files[key] = self.stack.enter_context(as_file(entry))
        return self._package_files[key]

    def __enter__(self):
        self._pool = _development.get()
        self._token=_current.set(self);return self
    def request(self, payload, node_command):
        # Reuse only the compiler process. Keep plugin bindings, rule sessions
        # and resource lifetimes private to the current command.
        if node_command not in self.drivers:
            driver = self._pool.borrow(node_command) if self._pool is not None else None
            if driver is not None:
                payload = {**payload, "newCommand": True}
            self.drivers[node_command] = driver or DriverSession(node_command)
        driver = self.drivers[node_command]
        try:
            return driver.request(payload)
        except BaseException as error:
            # Never reuse an out-of-sync response queue after a failed exchange.
            del self.drivers[node_command]
            finish_cleanup(error, _close_drivers([driver]))
            raise
    def __exit__(self,kind,error,traceback):
        errors=[]
        try:
            try:self.stack.__exit__(kind,error,traceback)
            except Exception as cause:errors.append(cause)
            for command, driver in self.drivers.items():
                if self._pool is not None and error is None and not errors and self._pool.accept(command, driver):
                    continue
                errors.extend(_close_drivers([driver]))
        finally:
            self.drivers.clear();self.rule_sessions.clear();self._package_files.clear();_current.reset(self._token)
        finish_cleanup(error,errors)


def _close_drivers(drivers):
    failures = []
    for driver in drivers:
        try:
            driver.close()
        except Exception as cause:
            failures.append(cause)
    return failures


@contextmanager
def development_session():
    """Keep compiler processes for sequential commands with a fixed toolchain."""
    pool = _DriverPool()
    token = _development.set(pool)
    primary = None
    try:
        yield
    except BaseException as error:
        primary = error
        raise
    finally:
        _development.reset(token)
        finish_cleanup(primary, pool.close())


def current_scope():return _current.get()


def check_scope(function):
    """Nested formal phases borrow the command's scope, without a public SDK API."""
    from functools import wraps
    @wraps(function)
    def wrapped(*args,**kwargs):
        if current_scope() is not None:return function(*args,**kwargs)
        with DriverScope():return function(*args,**kwargs)
    return wrapped
