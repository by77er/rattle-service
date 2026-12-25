#!/usr/bin/env python3
"""Breaks the code in many ways, and checks that the compiler or a proof refuses each one.

Run it from the repository's root:  tests/mutations.py [word]
With a word, it runs only the mutations whose names have it. It changes only a copy of the sources.
"""

import concurrent.futures
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

SERVICE, TOY, STACK = "service", "examples/toy", "examples/stack"
CONTEXT = "examples/context"

BRANCHES = """            Gate::Open(self.inner.call(request))
        } else {
            Gate::Shut(Some(Unauthorized))
"""
SWAPPED = """            Gate::Shut(Some(Unauthorized))
        } else {
            Gate::Open(self.inner.call(request))
"""

# What it breaks, the package, the file under its src/, the text to replace, and the new text.
MUTATIONS = [
    ("a request that fails the check goes on", SERVICE, "authorize",
     "            Gate::Shut(Some(Unauthorized))\n", "            Gate::Open(self.inner.call(request))\n"),
    ("the check is asked the wrong way round", SERVICE, "authorize", BRANCHES, SWAPPED),
    ("every request is refused", SERVICE, "authorize",
     "            Gate::Open(self.inner.call(request))\n", "            Gate::Shut(Some(Unauthorized))\n"),
    ("a full count gives a slot", SERVICE, "slots", "if self.in_use < self.limit {", "if self.in_use <= self.limit {"),
    ("a slot isn't counted", SERVICE, "slots", "            self.in_use += 1;\n", ""),
    ("a slot is counted twice", SERVICE, "slots", "self.in_use += 1;", "self.in_use += 2;"),
    ("a slot that is given back still counts", SERVICE, "slots", "        self.in_use -= many as u32;\n", ""),
    ("too much is given back", SERVICE, "slots", "self.in_use -= many as u32;", "self.in_use = 0;"),
    ("a slot is taken but not handed out", SERVICE, "slots",
     "Some(shares::lend(&mut self.ledger))", "{ let _lost = shares::lend(&mut self.ledger); None }"),
    ("a share of another ledger is handed out", SERVICE, "slots",
     "Some(shares::lend(&mut self.ledger))", "Some(shares::lend(&mut shares::ledger()))"),
    ("a slot without a share", SERVICE, "slots",
     "Slot { of: self, share: Some(share) }", "{ let _lost = share; Slot { of: self, share: None } }"),
    ("the limit grows", SERVICE, "slots", "self.in_use += 1;", "self.in_use += 1; self.limit = u32::MAX;"),
    ("the ledger isn't told of a loan", SERVICE, "shares", "    *ledger = rest;\n    share",
     "    let _lost = rest;\n    *ledger = Element::new();\n    share"),
    ("a canceled call keeps its slot", SERVICE, "holding", "let _it = self;", "std::mem::forget(self);"),
    ("the body gets a larger limit", SERVICE, "body_limit",
     "Limited::new(body, self.limit)", "Limited::new(body, u64::MAX)"),
    ("a body that says it is too large goes on", SERVICE, "body_limit",
     "Some(size) => size <= limit,", "Some(_) => true,"),
    ("a body at the limit is refused", SERVICE, "body_limit",
     "Some(size) => size <= limit,", "Some(size) => size < limit,"),
    ("a chunk that doesn't fit is passed on", SERVICE, "limited", "if size <= self.left {", "if true {"),
    ("chunks aren't counted", SERVICE, "limited", "                    self.left -= size;\n", ""),
    ("a body that was cut goes on", SERVICE, "limited", "                    self.is_over = true;\n", ""),
    ("a body that was cut seems to end well", SERVICE, "limited",
     "            return Poll::Ready(Some(Err(LayerError::Own(TooLarge))));", "            return Poll::Ready(None);"),
    ("a chunk that doesn't fit seems to end the body", SERVICE, "limited",
     "                    Poll::Ready(Some(Err(LayerError::Own(TooLarge))))", "                    Poll::Ready(None)"),
    ("a limit starts too high", SERVICE, "limited",
     "Limited { body, left: limit, is_over: false }", "Limited { body, left: u64::MAX, is_over: false }"),
    ("the header isn't set", SERVICE, "set_header", "                response.set_header(self.name, self.value);\n", ""),
    ("the response doesn't get the request's ID", SERVICE, "request_id",
     "                response.set_header(self.name, &self.value);\n", ""),
    ("a new ID isn't told to the request", SERVICE, "request_id",
     "            request.set_header(name, &id);\n", ""),
    ("a request's own ID is replaced", SERVICE, "request_id",
     "        Some(id) => (id, request),",
     "        Some(_) => {\n            let id = ids.next_id();\n            request.set_header(name, &id);\n"
     "            (id, request)\n        }"),
    ("a timeout is reported before its time", SERVICE, "race",
     "                Poll::Pending => Poll::Pending,",
     "                Poll::Pending => Poll::Ready(Err(LayerError::Own(self.late.take().unwrap()))),"),
    ("the clock is asked for another duration", SERVICE, "timeout",
     "self.clock.sleep(self.limit)", "self.clock.sleep(Duration::from_secs(1))"),
    ("a span never ends", SERVICE, "logging", "        span.end(&before);\n", "        let _lost = span;\n"),
    ("a context uses another job number", CONTEXT, "main",
     "number: job.number", "number: job.input"),
    ("a context belongs to another tenant", CONTEXT, "main",
     "Tenant { id: tenant }", "Tenant { id: 0 }"),
    ("a context changes the response", CONTEXT, "main",
     "future::ready(Ok(pair.request.input))", "future::ready(Ok(pair.context.number))"),
    ("a refused request looks fine", TOY, "world", "LayerError::Own(Unauthorized) => 401,",
     "LayerError::Own(Unauthorized) => 200,"),
    ("the stack checks for another token", STACK, "main", "check: Token { secret }", "check: Token { secret: 0 }"),
    ("the stack limits bodies to something else", STACK, "main", "limit: most_bytes }", "limit: 1000 }"),
    ("the stack sets another header", STACK, "main", "name: Name::Server, value: server", "name: Name::Trace, value: server"),
    ("the handler counts on smaller bodies than the stack allows", STACK, "main",
     "Sum { secret: 1, most: 10 }", "Sum { secret: 1, most: 9 }"),
    ("the handler counts on another token than the stack checks", STACK, "main",
     "Sum { secret: 1, most: 10 }", "Sum { secret: 3, most: 10 }"),
]

CRATES = {SERVICE: "rattle_service", TOY: "toy", STACK: "stack", CONTEXT: "context"}


def refusal(root, work, mutation):
    """The first error that the broken code gives, or none if it passes."""
    _, package, file, old, new = mutation
    trial = f"{CRATES[package]}.dev"
    runfiles = root / "bazel-bin" / package / f"{trial}.runfiles"
    copy = pathlib.Path(tempfile.mkdtemp(dir=work))
    shutil.copytree(runfiles / "_main", copy / "_main")
    for entry in runfiles.iterdir():
        if entry.name not in ("_main", "MANIFEST"):
            (copy / entry.name).symlink_to(entry)
    path = copy / "_main" / package / "src" / f"{file}.rt"
    source = path.read_text()
    if source.count(old) != 1:
        return f"BAD MUTATION: its text is there {source.count(old)} times"
    source = source.replace(old, new)
    path.chmod(0o644)
    path.write_text(source)
    run = subprocess.run(
        ["nice", "-n", "15", f"{package}/{trial}"], cwd=copy / "_main", text=True, capture_output=True,
        env={**os.environ, "RATTLE_DEV_STATE": str(copy / "state")}, check=False)
    output = run.stdout + run.stderr
    if run.returncode == 0:
        return None
    if len(sys.argv) > 1:
        print(output)
    errors = [line for line in output.splitlines() if line.startswith("error")]
    return errors[0] if errors else output[:300]


def main():
    root = pathlib.Path(__file__).resolve().parent.parent
    word = sys.argv[1] if len(sys.argv) > 1 else ""
    chosen = [mutation for mutation in MUTATIONS if word in mutation[0]]
    for package, crate in CRATES.items():
        subprocess.run(["bazel", "run", "--ui_event_filters=-info", "--noshow_progress", f"//{package}:{crate}.dev"],
                       cwd=root, check=True, stdout=subprocess.DEVNULL)
    missed = 0
    with tempfile.TemporaryDirectory() as work, concurrent.futures.ThreadPoolExecutor(3) as pool:
        for mutation, error in zip(chosen, pool.map(lambda it: refusal(root, work, it), chosen)):
            if error is None or error.startswith("BAD"):
                missed += 1
                print(f"MISSED   {mutation[0]}: {error or 'the broken code passes'}")
            else:
                print(f"refused  {mutation[0]}\n           {error[:150]}")
    print(f"{len(chosen) - missed} of {len(chosen)} broken versions were refused")
    sys.exit(missed != 0)


main()
