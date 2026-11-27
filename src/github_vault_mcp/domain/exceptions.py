class VaultError(Exception):
    pass


class GitHubAuthError(VaultError):
    pass


class GitHubAPIError(VaultError):
    pass


class RepositoryNotFoundError(VaultError):
    pass


class FileNotFoundInVaultError(VaultError):
    pass


class SyncInProgressError(VaultError):
    pass
