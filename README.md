# rattle-service

Services and layers for [Rattle](https://github.com/anthropics/rattle), with proofs. A service takes a request and
gives a response, some time later. A layer wraps a service in another one. The library knows no protocol and no
runtime: what a layer needs of a request, a response or the world, it asks for through a small trait.

**This is a research project.** It is unofficial, and not affiliated with or endorsed by Anthropic. It is built on Rattle, a
research preview with known holes, and isn't meant for production.

**Published 0.1.0 documentation** [`rattle_service`](https://by77er.github.io/rattle-doc/rattle_service/0.1.0/rattle_service/), made by [rattle-doc](https://github.com/by77er/rattle-doc): each item's contract and whether it is proved.

```rust
let guarded = Stack {
    inner: ConcurrencyLayer { slots: Arc::new(Slots::new(100)) },
    outer: AuthorizeLayer { check: Token { secret } },
}
.layer(handler);

let result = guarded.call(request).await;
```

In a `Stack`, `inner` wraps the service first, so a request passes `outer` before it.

| Layer | What it does | What it asks for |
| --- | --- | --- |
| `AuthorizeLayer` | Refuses a request that a check doesn't allow. | `Check<Request>` |
| `BodyLimitLayer` | Refuses a body that says it is too large, and cuts one that turns out to be. | `HasBody`, `Body` |
| `TimeoutLayer` | Gives up on a slow call. | `Clock` |
| `ConcurrencyLayer` | Refuses a call while all slots are taken. A call gives its slot back when it ends or is dropped. | nothing |
| `SetHeaderLayer` | Sets a header of each response. | `Headers` |
| `RequestIdLayer` | Gives each request an ID, and its response the same one. | `Headers`, `Ids` |
| `ContextLayer` | Passes each request on with a value chosen for it. | `ProvideContext<Request>` |
| `WithoutContextLayer` | Keeps that value with the call while the handler sees only the request. | a context that is `Drop + Send` |
| `LoggingLayer` | Tells a log when a call begins and how it ends. | `Log<Request>`, `Span<Result>` |
| `RecoveringLayer` | Makes a response of each error, so that layers around it see only responses. | `Recover<Error>` |

A service states what it needs of a request (`accepts`) and what its result has to do with the request (`answers`).
Each layer states both in terms of the service inside, so what a stack guarantees follows from its layers.
[`examples/stack`](examples/stack/src/main.rt) has seven layers around any handler, and proves this of the whole:
only requests with the right token and a limited body reach the handler, every reply has both headers, and a wrong
token gets status 401. [VERIFICATION.md](VERIFICATION.md) lists what is proved and what is only tested.

## A context for each call

Use `ContextLayer` outside the layers that need the context. A provider borrows the request and gives the call
a value of its own type. The inner service takes `WithContext { request, context }`, so it gets both together.
In [the example](examples/context/src/main.rt), a worker accepts a job only with its own job number and the
tenant it serves. The proof checks that the provider gives it just that, even through the logging layer.

For a handler that takes the original request, put `WithoutContextLayer` inside the layers that need the value.

```rust
let service = Stack {
    outer: ContextLayer { provider },
    inner: Stack { outer: LoggingLayer { log }, inner: WithoutContextLayer },
}
.layer(handler);
```

Here the log sees the request and its context. The handler sees just the request. The future keeps the context
until the call is dropped, including when the caller cancels. No shared slot holds a current request. To send work
to an executor, a service taking `WithContext` can use the value to scope the job before spawning it. The layer
itself makes no assumptions about how tasks run or how long a response body takes to send.

## Build

You need Linux on x86-64 with AVX2, Bazel, and a built checkout of Rattle at commit
[`3237c1496`](https://github.com/anthropics/rattle/commit/3237c1496bb7566637d2bacf51c67d8c984d4e56), built as its README says, at
`../ext/rattle/rattle` beside this repository, or named with `--override_module=rattle=/path/to/rattle/rattle`.

```sh
bazel build //...                       # checks every proof
bazel test //...                        # tries each layer
bazel run //examples/context            # a job with its tenant and number
bazel run //service:rattle_service.dev  # a quick trial of the proofs
tests/mutations.py                      # breaks the code in many ways; a proof has to refuse each
```

## Versioning

Releases follow [semantic versioning](https://semver.org): the version is in `MODULE.bazel`, and each release has a tag
`vX.Y.Z` and a GitHub release. While the version is 0.x, a minor release (0.1 → 0.2) may break what uses it, and a patch
release (0.1.0 → 0.1.1) only fixes. The public API is the public items of `@rattle_service//service:rattle_service`, the
contracts on those items, and the labels of those targets. A contract that asks more of its caller, or promises less, is
a breaking change. Examples, tests and tools may change in any release.

The `rat.toml` files are for [rat](https://github.com/querygraph/rat), a package manager for Rattle. A release changes the
version there too.

## Credits

The design takes after [Rama](https://github.com/plabayo/rama): a service is one `async` function without a readiness
step, and layers wrap services. The code is our own.

## Licence

Apache-2.0, as Rattle.
