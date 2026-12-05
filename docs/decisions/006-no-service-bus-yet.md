# Decision 006 - no Service Bus yet

Date: 2026-12-05. Status: accepted (Anmol, spec 07-infra D1).

## Why

- The guide puts Service Bus between the graph and the source adapters.
- Building it today would delay the case opener, the images and the deploy,
  and one process is enough for our volume.

## What we decide

- The graph asks sources through `EvidenceTransport`
  (`agent_plane/evs/transport.py`). Today that is `InProcessTransport`, which
  calls the adapters in the same process.
- Spec 07 Part F adds a Service Bus transport with the same two members. The
  graph does not change.

## What follows from it

- "Only EVS talks to the internet" is true in the code (only code in
  `agent_plane/evs/` makes web calls) but not yet enforced by the network.
  The README says so.
