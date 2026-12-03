"""勘误套件的状态码异常约定。

格式错误（spec JSON、回报字段、格位结构）→ 422；
无可行套件或现场回报与固定装法不符 → 409；
未知领取件/套件/回报/领取件下查不到的说明号 → 404。
"""


class KitFormError(ValueError):
    """表单字段或格位结构错误，HTTP 422。"""


class KitSpecError(KitFormError):
    """spec 不是合法的套件排印单，HTTP 422。"""


class KitNoPlan(Exception):
    """在给定额度与夹槽层数下不存在可行的四态固定装法，HTTP 409。"""


class KitMoveConflict(Exception):
    """旧页所见号、非本套件件号或装卸与该步固定动作不符，HTTP 409。"""


class UnknownKit(LookupError):
    """套件号不存在。"""


class UnknownKitReport(LookupError):
    """回报号不存在或不属于该套件。"""


class UnknownKitNote(LookupError):
    """说明编号在该领取件的排版说明中查不到。"""
