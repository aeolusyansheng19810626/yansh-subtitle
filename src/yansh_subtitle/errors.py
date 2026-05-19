class YanshError(Exception):
    exit_code = 1


class DependencyMissing(YanshError):
    exit_code = 3


class ConfigError(YanshError):
    exit_code = 4


class InputError(YanshError):
    exit_code = 2


class TranslationError(YanshError):
    exit_code = 5


class BurnError(YanshError):
    exit_code = 6


class WhisperNotInstalled(DependencyMissing):
    pass
