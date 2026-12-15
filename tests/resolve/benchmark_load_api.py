"""Time load, update and remove of N representations: legacy and load API.

Loads representations of an AYON project into a throwaway Resolve project
the way the tools call the loaders. Legacy loaders of another checkout
(e.g. develop) run one representation and one container at a time, as
the loader tool and the scene inventory call them; load plugins run as
one batch through 'LoadContext'. Each run is its own process, so each
loads its own 'ayon_resolve'.

    mkdir ../resolve-develop
    git archive origin/develop client | tar -x -C ../resolve-develop
    uv run --no-project --python 3.11 \\
        --with-requirements tests/requirements-resolve.txt \\
        python tests/resolve/benchmark_load_api.py \\
        --legacy-client ../resolve-develop/client -n 20 50

Needs a running Resolve Studio and the AYON server, which is only read:
AYON_SERVER_URL, AYON_API_KEY, AYON_PROJECT_NAME and AYON_BUNDLE_NAME
for the settings. Each update goes to the latest version, so the picked
representations are of an older version of products whose latest version
has a representation of the same name.
"""
import argparse
import collections
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
import uuid

TESTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_CLIENT = os.path.join(os.path.dirname(TESTS_DIR), "client")
PRODUCT_BASE_TYPES = {"plate", "render", "review"}
EXTENSIONS = {"mov", "mp4", "exr", "png", "jpg", "dpx"}
OPTIONS = {
    "LoadMedia": {},
    "LoadClip": {"load_how": "Sequentially in order"},
}
STEPS = ("load", "list", "update", "remove")


def select_representations(project_name):
    """Ids of representations to load, the same for every run."""
    import ayon_api
    from ayon_core.pipeline import Anatomy

    anatomy = Anatomy(project_name)
    products = {
        product["id"]: product
        for product in ayon_api.get_products(
            project_name,
            product_base_types=PRODUCT_BASE_TYPES,
            fields={"id", "name"},
        )
    }
    versions = {
        version["id"]: version
        for version in ayon_api.get_versions(
            project_name,
            product_ids=set(products),
            hero=False,
            fields={"id", "version", "productId"},
        )
    }
    latest = {}
    for version in versions.values():
        product_id = version["productId"]
        latest[product_id] = max(latest.get(product_id, 0), version["version"])

    by_name = collections.defaultdict(dict)
    for repre in ayon_api.get_representations(
        project_name,
        version_ids=set(versions),
        fields={"id", "name", "versionId", "files", "context"},
    ):
        ext = (repre["context"] or {}).get("ext")
        files = repre["files"]
        if ext not in EXTENSIONS or not files:
            continue
        if not os.path.exists(anatomy.fill_root(files[0]["path"])):
            continue
        version = versions[repre["versionId"]]
        key = (version["productId"], repre["name"])
        by_name[key][version["version"]] = repre["id"]

    candidates = []
    for (product_id, repre_name), repre_ids in by_name.items():
        older = [number for number in repre_ids if number < latest[product_id]]
        if latest[product_id] in repre_ids and older:
            candidates.append((
                products[product_id]["name"],
                repre_name,
                product_id,
                repre_ids[max(older)],
            ))
    candidates.sort()
    return [repre_id for *_, repre_id in candidates]


class RequestCounter:
    """Count HTTP requests to the server."""

    def __init__(self):
        import requests

        self.count = 0
        request = requests.Session.request

        def counted(session, *args, **kwargs):
            self.count += 1
            return request(session, *args, **kwargs)

        requests.Session.request = counted


def run(mode, plugin_name, repre_ids, project_name):
    """Load, list, update and remove; seconds and requests per step."""
    import DaVinciResolveScript

    from ayon_core.pipeline import register_host
    from ayon_core.pipeline.load import get_representation_contexts_by_ids
    from ayon_resolve.api import ResolveHost, utils
    from ayon_resolve.api.pipeline import LOAD_PATH

    app = DaVinciResolveScript.scriptapp("Resolve")
    if app is None:
        raise RuntimeError("Resolve does not answer scripts")
    utils.set_resolve_module(app, app.Fusion())
    manager = app.GetProjectManager()
    name = "ayon_tests_bench_{}".format(uuid.uuid4().hex[:8])
    project = manager.CreateProject(name)
    if not project:
        raise RuntimeError("Resolve could not create project " + name)

    counter = RequestCounter()
    timings = {}
    errors = collections.defaultdict(list)

    def timed(step, function):
        requests_before = counter.count
        start = time.perf_counter()
        output = function()
        timings[step] = {
            "seconds": round(time.perf_counter() - start, 3),
            "requests": counter.count - requests_before,
        }
        return output

    try:
        timeline = project.GetMediaPool().CreateEmptyTimeline("benchmark")
        project.SetCurrentTimeline(timeline)
        host = ResolveHost()
        register_host(host)

        contexts_by_id = get_representation_contexts_by_ids(
            project_name, repre_ids
        )
        contexts = [contexts_by_id[repre_id] for repre_id in repre_ids]
        options = OPTIONS[plugin_name]

        if mode == "legacy":
            from ayon_core.pipeline.load import (
                discover_loader_plugins,
                load_with_repre_context,
                register_loader_plugin_path,
                remove_container,
                update_container,
            )

            register_loader_plugin_path(LOAD_PATH)
            loader = next(
                plugin for plugin in discover_loader_plugins()
                if plugin.__name__ == plugin_name
            )

            def each(function, items, step):
                for item in items:
                    try:
                        function(item)
                    except Exception as exc:
                        errors[step].append(str(exc))

            timed("load", lambda: each(
                lambda context: load_with_repre_context(
                    loader, context, options=dict(options)
                ),
                contexts,
                "load",
            ))
            records = timed("list", lambda: list(host.get_containers()))
            loaded = len(records)
            timed("update", lambda: each(
                lambda record: update_container(record, -1),
                records,
                "update",
            ))
            records = list(host.get_containers())
            timed("remove", lambda: each(remove_container, records, "remove"))
        else:
            from ayon_core.pipeline.load import (
                LoadContext,
                LoadItem,
                RepresentationContext,
                register_load_plugin_path,
            )

            register_load_plugin_path(LOAD_PATH)
            load_context = LoadContext(host)
            load_context.get_plugins()
            items = [
                LoadItem(
                    RepresentationContext.from_legacy_dict(context),
                    dict(options),
                )
                for context in contexts
            ]
            result = timed("load", lambda: load_context.load_representations(
                plugin_name, items
            ))
            errors["load"] = [item.error for item in result.errors]
            records = timed("list", lambda: list(host.get_containers()))
            loaded = len(records)

            def from_records(records):
                return [
                    load_context.container_from_host_record(record)
                    for record in records
                ]

            result = timed("update", lambda: load_context.update_containers(
                from_records(records), -1
            ))
            errors["update"] = [item.error for item in result.errors]
            records = list(host.get_containers())
            result = timed("remove", lambda: load_context.remove_containers(
                from_records(records)
            ))
            errors["remove"] = [item.error for item in result.errors]
        left = len(list(host.get_containers()))
    finally:
        manager.CloseProject(project)
        manager.DeleteProject(name)

    return {
        "timings": timings,
        "errors": {step: messages for step, messages in errors.items() if messages},
        "loaded": loaded,
        "left": left,
    }


def child_env(client, core_client):
    """Environment of a run with 'client' as the ayon_resolve to load."""
    sys.path.insert(0, TESTS_DIR)
    from run_resolve_tests import resolve_locations

    locations = resolve_locations(platform.system().lower(), os.environ)
    env = dict(os.environ)
    env.setdefault("RESOLVE_SCRIPT_API", locations["api"])
    env.setdefault("RESOLVE_SCRIPT_LIB", locations["lib"])
    env["PYTHONPATH"] = os.pathsep.join([
        client,
        core_client,
        os.path.join(core_client, "ayon_core", "vendor", "python"),
        os.path.join(env["RESOLVE_SCRIPT_API"], "Modules"),
    ])
    env.setdefault("AYON_MENU_LABEL", "AYON")
    # set by the AYON launcher, legacy loaders find their settings by it
    env["AYON_HOST_NAME"] = "resolve"
    env["QT_API"] = "pyside6"
    return env


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--legacy-client", help="'client' folder with the legacy loaders"
    )
    parser.add_argument(
        "--client", default=REPO_CLIENT,
        help="'client' folder with the load plugins (default: this repo)",
    )
    parser.add_argument("--core", help="ayon-core checkout")
    parser.add_argument("-n", type=int, nargs="+", default=[20, 50])
    parser.add_argument(
        "--plugin", nargs="+", default=list(OPTIONS), choices=list(OPTIONS)
    )
    parser.add_argument("--mode", choices=["legacy", "new"], help="internal")
    parser.add_argument("--ids", help="internal: file with representation ids")
    args = parser.parse_args()

    project_name = os.environ["AYON_PROJECT_NAME"]
    if args.mode:
        with open(args.ids) as stream:
            repre_ids = json.load(stream)
        result = run(args.mode, args.plugin[0], repre_ids, project_name)
        print("RESULT " + json.dumps(result))
        return 0

    sys.path.insert(0, TESTS_DIR)
    from run_resolve_tests import find_core_client

    core_client = find_core_client(args.core)
    if not core_client:
        print("ayon-core not found: pass --core or set AYON_CORE_ROOT")
        return 2
    sys.path[:0] = [
        core_client, os.path.join(core_client, "ayon_core", "vendor", "python")
    ]
    repre_ids = select_representations(project_name)
    print(f"{len(repre_ids)} representations to pick from")

    modes = [("new", os.path.abspath(args.client))]
    if args.legacy_client:
        modes.insert(0, ("legacy", os.path.abspath(args.legacy_client)))

    header = "{:<10} {:>3} {:<6}".format("plugin", "n", "mode") + "".join(
        f" {step:>16}" for step in STEPS
    ) + "  loaded left errors"
    rows = [header]
    for plugin_name in args.plugin:
        for count in args.n:
            if count > len(repre_ids):
                print(f"Only {len(repre_ids)} representations, skip n={count}")
                continue
            with tempfile.NamedTemporaryFile(
                "w", suffix=".json", delete=False
            ) as stream:
                json.dump(repre_ids[:count], stream)
            try:
                for mode, client in modes:
                    output = subprocess.run(
                        [
                            sys.executable, os.path.abspath(__file__),
                            "--mode", mode,
                            "--plugin", plugin_name,
                            "--ids", stream.name,
                        ],
                        env=child_env(client, core_client),
                        capture_output=True,
                        text=True,
                    )
                    lines = [
                        line for line in output.stdout.splitlines()
                        if line.startswith("RESULT ")
                    ]
                    if not lines:
                        print(output.stdout[-2000:], output.stderr[-4000:])
                        rows.append(f"{plugin_name:<10} {count:>3} {mode:<6}"
                                    " failed")
                        continue
                    result = json.loads(lines[-1][len("RESULT "):])
                    timings = result["timings"]
                    rows.append(
                        f"{plugin_name:<10} {count:>3} {mode:<6}" + "".join(
                            " {:>8.3f}s {:>4}rq".format(
                                timings[step]["seconds"],
                                timings[step]["requests"],
                            )
                            for step in STEPS
                        )
                        + "  {:>6} {:>4} {}".format(
                            result["loaded"], result["left"],
                            {
                                step: len(messages)
                                for step, messages in result["errors"].items()
                            } or "-",
                        )
                    )
                    print(rows[-1], flush=True)
                    for step, messages in result["errors"].items():
                        for message in sorted(set(messages)):
                            print(f"    {step}: {message}")
            finally:
                os.remove(stream.name)
    print("\n".join(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
