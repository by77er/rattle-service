# What is proved

`bazel build //...` checks every proof here. "Proved" means for every run, every request type, every inner service
and every order of threads. "Tested" means that `bazel test //...` tried it.

## How a proof about "any inner service" works

`Service` has two members that exist only for proofs. `accepts` says which requests a service has to be ready for, and
nobody can call it without a proof that the request is one of them. `answers` says how a result relates to its request.
A layer is written for an unknown inner service, so nothing is known of that service's `accepts`. The only way to get
the right to call it is from the layer's own caller, and there the layer says when it needs it. `Authorize`, for
example, asks for it only *if the check allows the request*. If its code could call the inner service with any other
request, its proof would fail. That is what "never reaches the inner service" means below.

## The layers

| Property | Status | Where | Relies on |
| --- | --- | --- | --- |
| A request that the check doesn't allow never reaches the inner service, and gets `Unauthorized`. | Proved | `authorize.rt`, `Guards.antt` | The check says yes exactly for what it calls allowed (part of `Check`). |
| An allowed request goes on as it is, and the result is the inner service's own. | Proved | `authorize.rt`, `Guards.antt` | |
| A body that says it is over the limit doesn't reach the inner service, and the caller gets `TooLarge`. | Proved | `body_limit.rt`, `Guards.antt` | |
| Any other request reaches the inner service only with its body in a `Limited` that starts with the whole limit. | Proved | `body_limit.rt`, `Guards.antt` | `HasBody::join` puts the body where it says it does. |
| Each read of a `Limited` does what the function `read` in `Reading.antt` says. | Proved | `limited.rt` | |
| For any number of such reads, one after another: the chunks passed on and the room left add up to the limit, so never more than the limit gets through. | Proved | `within` in `Reading.antt` | `Body::chunk_size` gives the size that the body claims for a chunk. |
| If the body gave more than the limit, the reader got `TooLarge`; from then on it gets nothing else. | Proved | `cut`, `refused` in `Reading.antt` | |
| If the reader never got `TooLarge`, it got every chunk that the body gave, in order. | Proved | `whole` in `Reading.antt` | |
| `TimedOut` is given only after the clock's sleep of exactly this limit has ended. Any other result is the inner service's own. | Proved | `timeout.rt`, `Races.antt`, `Guards.antt` | What the end of a sleep means is up to `Clock`. |
| Those who hold slots are never more than the limit. | Proved | `Slots::give_back_all`, `Ledger.antt` | Its contract is the proof: whoever brings `n` slots of one `Slots` learns `n ≤ limit`. |
| A call that runs holds a slot, and the same one until its future is gone. | Proved | `concurrency.rt`, `holding.rt`, `Guards.antt` | |
| Dropping a call at any time drops what it holds. | Proved | `Holding::cancel`, `finished` in `holding.rt` | Shown for a kept value of any type, so for a `Slot` too. |
| Taking a slot adds one to the count and giving it back takes one off. None is refused unless the count is at the limit. | Proved | `Count` in `slots.rt` | |
| For any run of such steps from zero, the count is what was taken less what was given back, and is zero once all was given back. | Proved | `SlotHistories.antt` | That a run of the program is such a run is a reading of the lock, not a theorem. |
| Dropping a `Slot` takes that step, so that no slot leaks. | **Tested** | `tests/layers` | See below. |
| Every response has the header with the value. Its other headers and what `keeps` names are as before. An error is as before. | Proved | `set_header.rt`, `Headers.antt` | `Headers::set_header` does what it says. |
| The inner service gets the request with an ID: its own if it had one, otherwise one from `Ids`. The response gets the same ID. | Proved | `request_id.rt`, `Headers.antt` | The same |
| The inner service is called with the original request and a context the provider allows for it. Its answer relation holds for that pair and the result. | Proved | `context.rt` | The provider states the relation in `provides`. |
| An adapted handler takes the original request, and the result satisfies its original answer relation. The future keeps the context across polls. | Proved | `context.rt`, `holding.rt` | |
| Overlapping calls get their own labels. Success, refusal and cancellation before and after a poll each release the label once. | Tested | `tests/layers/src/context.rt` | The caller drops the future. |
| Logging changes no request and no result. The log hears of each request, and of that call's own result, with the same span. | Proved | `logging.rt` | |
| With `Recovering`, every result is a response: the inner one, or one that the hook made of the inner error. | Proved | `recover.rt` | |
| No arithmetic overflows, and no safe use of the library is undefined behavior. | Proved | everywhere | |

## Layers together

| Property | Status | Where |
| --- | --- | --- |
| For every job and tenant, the logged job reaches the worker only with the worker's tenant and the job's own number. Any result is the original input in `Ok`. | Proved | `run` in `examples/context` |
| `Stack` makes just what its two layers make, one after the other. | Proved | `layer.rt` |
| In the example's stack of seven layers around **any** handler: the handler is only ever called with requests that have the right token, and with a body that is limited to the stack's limit. | Proved | `answer` in `examples/stack` |
| Every reply of that stack has the server header with its value, and an ID, however the call went: refused, too large, busy, timed out, failed or fine. | Proved | the same |
| A request with the wrong token gets status 401 there. | Proved | the same |
| If the whole program, run on a wrong token, ends, it ends with 0, which it gives only if the reply has 401 and both headers. | Proved | `main` in `examples/stack` |
| A handler that counts the bytes of its body never counts more than the limit. | Proved | `Sum` in `examples/toy` |

These follow from the contracts of the layers alone. The proof in `examples/stack` never looks into their code.

## What isn't proved, and why

- **That dropping a `Slot` gives it back.** Its destructor passes the share to `Count::give_back`, which is proved to
  free one slot. But a destructor's contract may only speak of the value that is dropped, and the count is behind a
  lock that others change, so there is no statement of the form "the count is now one less" to prove. A `Slot` that
  forgot its share would be a leak, and the proofs wouldn't notice. (The limit would still hold.) The tests
  cancel calls before their first poll, while they wait, and at random over 100,000 steps, and count the free slots after.
- **That nothing panics.** Rattle's proofs allow a panic unless a function rules it out, and these don't, since the
  inner service may panic. A layer's own future panics only if it is polled again after it was ready, as an `async fn`'s does.
- **That a call ends.** Nothing here says that a future is ever ready, or that a timeout comes in time. That is up to the
  inner service, the clock and the executor. Nor is it proved that a pending call wakes its task. Each future here polls
  those inside with the caller's own context, and returns `Pending` only if they did.
- **What the context means.** The provider defines `provides`. Different calls may choose equal values.
  Installing the value in an executor and propagating it to child tasks are outside this protocol-independent library.
- **That IDs differ.** `Ids` may state what its IDs are (`gave`). The library doesn't ask for more.
- **What comes after the response.** A slot is given back when the call's future is gone, so a response whose body is
  still being sent no longer counts. A timeout ends there too.
- **`mem::forget`.** A future that is forgotten and never dropped keeps its slot, as in Rust.
- **The answers when a result is refused.** `Busy` is proved to be a possible result, but `answers` doesn't say that the slots
  were all taken at that moment. `Count::take` is proved to refuse only then, and the tests compare it with a count.
- **The log's order.** That the log hears of a request *before* the inner service is called is how the code is written,
  not a theorem.

## Trusted

- Rattle, its checker and its standard library, with what they rest on.
- `unsafe impl Algebra for Shares` in `shares.rt` is the only `unsafe`. The word marks every algebra. It leaves nothing to
  trust here: its laws are proved in `Shares.antt`, and it is only used in ghost state.
- No axioms, no `unsafe` blocks, and no clause that is skipped or only checked when it runs.
- `tests/layers` is built without proofs. It is a test.

## Are the statements empty?

`tests/mutations.py` breaks the code in many ways, one at a time, such as a check that is ignored, a slot that isn't
counted, or a chunk that isn't measured. The compiler or a proof refuses every one.
