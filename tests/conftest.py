"""测试只用纯 Python 模块；main.py 依赖的 AstrBot 用一组最小桩代替，只够把文本处理逻辑跑起来。"""

import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _install_astrbot_stubs() -> None:
    if "astrbot" in sys.modules:
        return

    def module(name: str, **attrs):
        mod = types.ModuleType(name)
        mod.__dict__.update(attrs)
        sys.modules[name] = mod
        return mod

    class _Comp:
        def __init__(self, text: str = "", **kwargs):
            self.text = text
            self.__dict__.update(kwargs)

    class Plain(_Comp):
        pass

    class Record(_Comp):
        @classmethod
        def fromFileSystem(cls, path):
            return cls(file=path)

    class At(_Comp):
        pass

    class AtAll(_Comp):
        pass

    class Reply(_Comp):
        pass

    def _decorator_factory(*_args, **_kwargs):
        def deco(fn):
            return fn

        return deco

    class _Filter:
        def __getattr__(self, _name):
            return _decorator_factory

    class _Logger:
        def __getattr__(self, _name):
            return lambda *a, **k: None

    class TextPart:
        def __init__(self, text=""):
            self.text = text

        def mark_as_temp(self):
            return self

    module("astrbot")
    module(
        "astrbot.api",
        AstrBotConfig=dict,
        logger=_Logger(),
    )
    module(
        "astrbot.api.message_components",
        Plain=Plain,
        Record=Record,
        At=At,
        AtAll=AtAll,
        Reply=Reply,
    )
    module("astrbot.api.event", AstrMessageEvent=object, filter=_Filter())
    module("astrbot.api.star", Context=object, Star=object)
    module(
        "astrbot.api.web",
        error_response=lambda *a, **k: None,
        json_response=lambda *a, **k: None,
        request=None,
    )
    module("astrbot.api.agents", TextPart=TextPart)
    module("astrbot.api.util", get_astrbot_data_path=lambda: "/tmp/astrbot_test_data")
    sys.modules["astrbot"].api = sys.modules["astrbot.api"]


_install_astrbot_stubs()
