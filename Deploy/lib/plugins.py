"""Base classes of the optional deployment modules.

Every optional mode lives in its own file under ``targets/`` or ``services/`` (or in
``miniprogram.py``). The registry only loads files that exist, so ``deploy.sh prune``
removes a mode by deleting the files listed in ``files``.
"""


class Plugin:
    name = ""  # Value used in deployment configuration, e.g. "static" or "mysql".
    module = ""  # Identifier used by prune and documentation markers.
    title = ""
    files = ()  # Repository files owned by this module.
    package_scripts = ()  # Frontend/package.json scripts owned by this module.
    defaults = {}
    secrets = ()
    local_keys = ()  # Paths on the controller machine; never sent to the server.

    def validate(self, config):
        pass

    def preflight(self, config, component):
        pass


class FrontendTarget(Plugin):
    builds_image = False
    serves_nginx_site = False  # The server's panel Nginx hosts this frontend's domain.
    retain_initial_entry = False

    def configure(self, config, explicit):
        """Fill defaults that depend on other values; ``explicit`` holds configured keys."""

    def origin(self, config):
        return config["FRONTEND_URL"]

    def location(self, config):
        raise NotImplementedError

    def read_entry(self, deployer, config):
        raise NotImplementedError

    def write_entry(self, deployer, config, content):
        raise NotImplementedError

    def publish(self, deployer, record, artifact):
        raise NotImplementedError

    def apply(self, deployer, state):
        pass

    def withdraw(self, deployer, attempted, previous):
        pass

    def compose_files(self):
        return ()

    def after_backend(self, deployer, state):
        pass

    def nginx_site(self, config):
        return None

    def ask(self, wizard, values, probe):
        pass

    def checklist(self, values):
        return []


class DockerService(Plugin):
    mode_key = ""
    compose_file = ""

    def prepare(self, deployer, config, private):
        pass

    def ask(self, wizard, values, backend):
        pass
