"""Native asyncio instance/mailbox owner; execution is supplied by host bindings."""
import asyncio
import inspect
from concurrent.futures import Future
from collections import deque
from dataclasses import dataclass
from functools import partial

from vibeflow.core.workflows.coordination import TERMINAL, validate_descriptor
from vibeflow.core.workflows.entries import choose_entry
from vibeflow.core.workflows.references import launch_configuration, workflow_reference
from .async_support import cancel_once, is_cancellation, owned_thread
from .protocol import CoordinationError, instance_id, json_value, error_record


def _key(reference):
    return reference['root'], reference['path']


@dataclass(frozen=True)
class _Binding:
    descriptor: dict
    runner: object
    sync_signal_factory: object = None


def _run_immediate(runner, inputs, options):
    result = runner(inputs, options)
    if inspect.isawaitable(result) or isinstance(result, Future):
        if inspect.iscoroutine(result):
            result.close()
        raise CoordinationError('VF_COMPLETION_MISMATCH', 'synchronous target returned pending work')
    return result


class Coordinator:
    def __init__(self, *, launches=(), launcher=None):
        self.instances, self.bindings = {}, {}
        self.launches = [dict(item, workflow=workflow_reference(item['workflow']),
                              launch=launch_configuration(item['launch'])) for item in launches]
        self.launcher = launcher
        self.closed = False

    def bind(self, descriptor, runner, *, sync_signal_factory=None):
        """Bind execution and, for a managed sync run, its optional stop signal."""
        descriptor = validate_descriptor(json_value(descriptor))
        key = _key(descriptor['workflow'])
        if key in self.bindings:
            raise CoordinationError('VF_WORKFLOW_BOUND', str(key))
        self.bindings[key] = _Binding(descriptor, runner, sync_signal_factory)
        for action in descriptor.get('calls', ()):
            if action['operation'] == 'call':
                self.launches.append({**action, 'caller':descriptor['workflow']})
        return self

    def _instance(self, identifier):
        try:
            return self.instances[identifier]
        except KeyError as cause:
            raise CoordinationError('VF_INSTANCE_UNKNOWN', str(identifier)) from cause

    def _notify(self, item):
        event = item['changed']
        item['changed'] = asyncio.Event()
        event.set()

    def reserve(self, *, identifier=None, workflow=None, inputs=None, entry=None):
        if self.closed:
            raise CoordinationError('VF_SCOPE_CLOSED', 'coordinator is closed')
        identifier = identifier or instance_id()
        if identifier in self.instances:
            raise CoordinationError('VF_INSTANCE_EXISTS', identifier)
        if entry is None and isinstance(workflow, dict):
            entry = workflow.get('entry')
        item = dict(id=identifier, workflow=workflow, entry=entry,
                    inputs=json_value(inputs or {}), state='starting', registered=False, stop_requested=False,
                    stop_supported=False, outputs=None, error=None, pid=None, mailboxes={}, changed=asyncio.Event(), task=None)
        self.instances[identifier] = item
        return item

    def register(self, request):
        preferred_entry = request.get('entry')
        if preferred_entry is not None and (not isinstance(preferred_entry, str) or not preferred_entry.strip()):
            raise CoordinationError('VF_WORKFLOW_ENTRY', 'entry must name an entry')
        identifier = request.get('id')
        item = self._instance(identifier) if identifier in self.instances else self.reserve(identifier=identifier)
        if item['registered'] or item['state'] in TERMINAL:
            raise CoordinationError('VF_INSTANCE_EXISTS', item['id'])
        expected, actual = item['workflow'], request.get('workflow')
        if isinstance(actual, dict):
            actual = workflow_reference(actual, root=expected['root'] if isinstance(expected,dict) else '')
        if isinstance(expected,dict) and actual is not None and (not isinstance(actual,dict) or _key(expected) != _key(actual)):
            self.complete(item, 'failed', error={'code':'VF_WORKFLOW_MISMATCH',
                'message':f'registered workflow {actual!r} differs from declared target {expected!r}'})
            raise CoordinationError('VF_WORKFLOW_MISMATCH', item['id'])
        if item['entry'] is None:
            registered_entry = actual.get('entry') if isinstance(actual, dict) else None
            item['entry'] = registered_entry or preferred_entry
        item.update(registered=True, state='running', workflow=expected or actual,
                    stop_supported=bool(request.get('stop_supported')), pid=request.get('pid'))
        self._notify(item)
        return {k:item[k] for k in ('id','inputs','entry','workflow')}

    def status(self, item):
        return json_value({k:item[k] for k in ('id','state','outputs','error','pid','workflow','entry')})

    def complete(self, item, state, outputs=None, error=None):
        if state not in TERMINAL:
            raise ValueError('completion state must be terminal')
        if item['state'] in TERMINAL:
            raise CoordinationError('VF_INSTANCE_ENDED', item['id'])
        item.update(state=state, outputs=json_value(outputs), error=json_value(error))
        self._notify(item)
        return self.status(item)

    def launched_process_exited(self, item, pid, code):
        if item['state'] in TERMINAL:
            return
        if item['registered'] and item['pid'] == pid:
            self.complete(item, 'failed', error={
                'code': 'VF_HOST_EXITED',
                'message': f'workflow host exited with code {code} without reporting completion',
            })
        elif code and not item['registered']:
            self.complete(item, 'failed', error={
                'code': 'VF_LAUNCH_FAILED',
                'message': f'launcher exited with code {code} before registration',
            })

    def send(self, sender, identifier, payload, port='default'):
        self._instance(sender)
        item = self._instance(identifier)
        if item['state'] in TERMINAL:
            raise CoordinationError('VF_INSTANCE_ENDED', identifier)
        item['mailboxes'].setdefault(port,deque()).append(json_value({'sender':sender,'port':port,'payload':payload}))
        self._notify(item)

    async def wait_for(self, operation, identifier, *, port='default', timeout=None, signal=None):
        item = self._instance(identifier)
        loop = asyncio.get_running_loop()
        deadline = None if timeout is None else loop.time()+timeout
        while True:
            if self.closed:
                raise CoordinationError('VF_SCOPE_CLOSED', 'coordinator is closed')
            if signal is not None and signal.aborted:
                # Deliver abort as native task cancellation at the wait boundary.
                # A queued cancellation must not first arrive in user finally.
                cancel_once(asyncio.current_task())
                await asyncio.sleep(0)
                raise asyncio.CancelledError
            event = item['changed']
            if operation == 'ready':
                if item['registered']:return {'id':identifier}
                if item['state'] in TERMINAL:raise CoordinationError('VF_LAUNCH_FAILED', str(item['error']))
            if operation == 'wait' and item['state'] in TERMINAL:return self.status(item)
            if operation == 'control' and (item['stop_requested'] or item['state'] in TERMINAL):
                return {'stop':item['stop_requested'],'ended':item['state'] in TERMINAL}
            if operation in {'receive', 'receive_ready'}:
                mailbox = item['mailboxes'].get(port)
                if mailbox:
                    return {'ready': True} if operation == 'receive_ready' else mailbox.popleft()
                if item['state'] in TERMINAL:raise CoordinationError('VF_INSTANCE_ENDED', identifier)
            remaining = None if deadline is None else deadline-loop.time()
            if remaining is not None and remaining <= 0:raise CoordinationError('VF_WAIT_TIMEOUT', identifier)
            task = asyncio.current_task()
            unsubscribe = signal.subscribe(lambda reason:loop.call_soon_threadsafe(cancel_once, task)) if signal else lambda:None
            try:
                await asyncio.wait_for(event.wait(), remaining)
            except TimeoutError as cause:
                raise CoordinationError('VF_WAIT_TIMEOUT', identifier) from cause
            finally:
                unsubscribe()

    def _target(self, reference):
        reference = workflow_reference(reference)
        try:binding = self.bindings[_key(reference)]
        except KeyError as cause:raise CoordinationError('VF_WORKFLOW_UNBOUND', str(reference)) from cause
        descriptor = binding.descriptor
        entry = choose_entry(descriptor.get('entries',{}),descriptor.get('default_entry',''),reference.get('entry'))
        return reference, binding, entry

    def invoke_sync(self, request, *, sender=None, _dispatch=lambda callback:callback()):
        def prepare():
            if self.closed:raise CoordinationError('VF_SCOPE_CLOSED','coordinator is closed')
            reference = self._reference(request['workflow'], sender)
            self._declared(sender, reference, 'invoke_sync')
            reference, binding, entry = self._target(reference)
            if binding.descriptor['entry_mode'] != 'sync':raise CoordinationError('VF_WORKFLOW_SYNC_UNSUPPORTED',str(reference))
            inputs = json_value(request.get('inputs',{}))
            item=self.reserve(workflow=reference, entry=entry)
            self.register({'id':item['id'],'workflow':reference})
            options = {'entry':item['entry'],'workflow_instance_id':item['id'],
                       'workflow_session':self.session(item['id'])}
            return reference, binding.runner, entry, item, inputs, options
        reference, runner, entry, item, inputs, options = _dispatch(prepare)
        try:
            # Keep computation in the current call/thread. Only coordination
            # state crosses to the owner's event loop when the caller is a worker.
            return json_value(_run_immediate(runner, inputs, options))
        except BaseException as error:
            invocation = {'id':item['id'], 'workflow':reference, 'entry':entry}
            error.workflow_calls = [*getattr(error, 'workflow_calls', ()), invocation]
            error.add_note(f"synchronous workflow {reference!r}, instance {item['id']}")
            raise
        finally:
            _dispatch(lambda:self.instances.pop(item['id'],None))

    def _reference(self, reference, sender):
        owner = self._instance(sender)['workflow'] if sender else None
        return workflow_reference(reference, root=owner.get('root','') if isinstance(owner,dict) else '')

    def _declared(self, sender, reference, operation):
        if sender is None:
            return
        owner = self._instance(sender)['workflow']
        binding = self.bindings.get(_key(owner)) if isinstance(owner,dict) else None
        if binding and not any(action['operation'] == operation and action['workflow'] == reference
                               for action in binding.descriptor.get('calls', ())):
            raise CoordinationError('VF_WORKFLOW_UNDECLARED', f'{operation} target was not declared')

    async def run(self, reference, inputs=None):
        """Explicit host entry, using the same owned execution path as Call."""
        reference, binding, entry = self._target(reference)
        item = self.reserve(workflow=reference, inputs=inputs, entry=entry)
        self.register({'id':item['id'],'workflow':reference,'stop_supported':True})
        self._start(item, binding)
        await asyncio.shield(item['task'])
        return self.status(item)

    def _start(self, item, binding):
        async def execute():
            try:
                inputs = json_value(item['inputs'])
                options = {'entry':item['entry'],
                    'workflow_instance_id':item['id'],
                    'workflow_session':self.session(item['id'])}
                if binding.descriptor['entry_mode'] == 'sync':
                    signal = binding.sync_signal_factory() if binding.sync_signal_factory is not None else None
                    if signal is not None:
                        options['signal'] = signal
                    result = await owned_thread(partial(_run_immediate, binding.runner, inputs, options),
                        name="vibeflow-workflow", on_cancel=signal.request_stop if signal is not None else None)
                else:
                    result = binding.runner(inputs, options)
                    if inspect.isawaitable(result):
                        result = await result
                self.complete(item,'succeeded',result)
            except BaseException as error:
                self.complete(item,'cancelled' if is_cancellation(error) else 'failed',
                              error=self._error(error))
        from contextvars import Context
        item['task'] = asyncio.create_task(execute(),context=Context())
        def completed(task):
            if task.cancelled() and item['state'] not in TERMINAL:self.complete(item,'cancelled')
        item['task'].add_done_callback(completed)

    _error = staticmethod(error_record)

    async def call(self, sender, request, *, wait_ready=True, signal=None):
        if signal is not None:
            signal.throw_if_aborted()
        reference = self._reference(request['workflow'], sender)
        launch = launch_configuration(request['launch'])
        declarations = [item for item in self.launches if item['workflow']==reference and item['launch']==launch
                        and (not item.get('caller') or isinstance(self._instance(sender)['workflow'],dict)
                             and _key(item['caller'])==_key(self._instance(sender)['workflow']))]
        if not declarations:raise CoordinationError('VF_LAUNCH_UNDECLARED','Call must match a declared workflow and launch')
        entry = None
        if launch['kind']=='in_process':
            _, binding, entry = self._target(reference)
        elif self.launcher is None:
            raise CoordinationError('VF_LAUNCH_UNSUPPORTED','process launcher was not supplied')
        item = self.reserve(workflow=reference, inputs=request.get('inputs'), entry=entry)
        if launch['kind']=='process':
            try:self.launcher(item,launch,declarations)
            except Exception as error:
                self.complete(item,'failed',error={'code':'VF_LAUNCH_FAILED','message':str(error)})
                raise
        else:
            self.register({'id':item['id'],'workflow':reference,'stop_supported':True})
            self._start(item, binding)
        if not wait_ready:return {'id':item['id']}
        return await self.wait_for('ready',item['id'],timeout=request.get('timeout'),signal=signal)

    def request_stop(self, item, workflow=None):
        if workflow is not None:
            reference=workflow_reference(workflow)
            if not isinstance(item['workflow'],dict) or _key(reference)!=_key(item['workflow']):
                raise CoordinationError('VF_WORKFLOW_MISMATCH',item['id'])
        if item['state'] not in TERMINAL:
            if not item['stop_supported']:raise CoordinationError('VF_STOP_UNSUPPORTED',item['id'])
            item.update(stop_requested=True,state='stopping')
            if item['task'] is not None:cancel_once(item['task'])
            self._notify(item)


    def session(self, identifier):
        from .operations import CoordinatorSession
        return CoordinatorSession(self, identifier)

    def release(self, identifier):
        item=self._instance(identifier)
        if item['state'] not in TERMINAL:raise CoordinationError('VF_INSTANCE_RUNNING',identifier)
        del self.instances[identifier]

    async def aclose(self):
        self.closed=True
        tasks=[]
        for item in self.instances.values():
            self._notify(item)
            if item['task'] is not None:
                if item['state'] not in TERMINAL:self.request_stop(item)
                tasks.append(item['task'])
        await asyncio.gather(*tasks,return_exceptions=True)
        self.instances.clear()
