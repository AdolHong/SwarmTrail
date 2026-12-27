"""Test-only admission of a synchronous simulated host effect on the gateway loop."""
import asyncio
from concurrent.futures import Future
from hashlib import sha256

from binding import Hold, digest, require
from swarmtrail import identity, managed


async def start(channel, binding, action):
    """Order revocation against the simulated action without copying the grant state.

    No network I/O, store reentry or async host work inside the writer. The private
    journal belongs to the event loop thread. Its effects cannot roll back with M0.
    """
    access = channel.lab.access
    loop = asyncio.get_running_loop()
    sender, peer = binding.origin.agent.actor, binding.peer.actor
    expected = channel.candidate.get()
    receiving = expected is not None
    target = sender if receiving else peer
    outcome = Future()

    async with access.lock:
        sessions = [access.current.get(k) for k in (sender, peer)]
        require(all(sessions), "offline")
        source, assistant = sessions
        generation = channel.host.connection_generation

        def current():
            return (source.connection.device_id == binding.origin.device
                    and source.connection.generation == generation
                    and assistant.connection.device_id == binding.executor.device
                    and assistant.connection.generation == channel.lab.assistant_generation
                    and all(s.connection.is_current() for s in sessions))

        def perform():
            if not outcome.set_running_or_notify_cancel():
                return
            try:
                require(current() and generation == channel.host.connection_generation,
                        "stale_connection")
                channel.adapter.check_bound(binding)
                outcome.set_result(action())
            except BaseException as exc:
                outcome.set_exception(exc)

        def decide(tx):
            actor = identity.authenticate(tx, (source if receiving else assistant).profile.token)
            try:
                require(actor == target and current() and
                        identity.authenticate(tx, source.profile.token) == sender and
                        identity.authenticate(tx, assistant.profile.token) == peer, "identity_changed")
                require(tx.live_direction(binding.grant, sender, peer), "grant_closed")
                link = tx.bound_event(sender, sha256(binding.event.encode()).digest())
                require(link and link["device_id"] == binding.origin.device
                        and link["generation"] <= source.connection.generation
                        and link["request_id"] == binding.request and link["grant_id"] == binding.grant
                        and link["recipient_id"] == peer, "mapping_mismatch")
                chain = tx.history(binding.request)
                require(len(chain) == (2 if receiving else 1) and digest(chain[0]) == binding.root
                        and chain[-1] in tx.inbox(target), "not_pending")
                if receiving:
                    require(chain[-1] == expected, "reply_changed")
                else:
                    require(link["generation"] == source.connection.generation, "stale_connection")
            except Hold as exc:
                tx.audit(audit_id=managed.new_id("a"), occurred_at=managed.timestamp(),
                         action="host_start", actor_id=actor, outcome="deny", basis=str(exc))
                return str(exc)

            tx.audit(audit_id=managed.new_id("a"), occurred_at=managed.timestamp(),
                     action="host_start", actor_id=actor, outcome="allow", basis="original_grant",
                     grant_id=binding.grant, request_id=binding.request)
            # The worker retains BEGIN IMMEDIATE until the synchronous callback exits.
            loop.call_soon_threadsafe(perform)
            try:
                outcome.exception(timeout=5)
            except TimeoutError:
                if outcome.cancel():
                    raise
                outcome.exception()
            # Preserve the admission audit even on host failure. The original
            # exception is propagated to the caller after the transaction ends.
            return None

        work = asyncio.create_task(access.store.arun(decide))
        try:
            denial = await asyncio.shield(work)
        except asyncio.CancelledError:
            outcome.cancel()
            await asyncio.shield(work)
            raise
        if denial:
            raise Hold(denial)
        return outcome.result()
