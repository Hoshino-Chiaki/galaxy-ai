import hashlib
import json
from jsonschema import Draft202012Validator
from galaxy_cli.douyin import ID
from ..auth import AuthFailure


def fingerprint(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def account_ids(values):
    if not isinstance(values,list) or not 1<=len(values)<=100 or not all(Draft202012Validator(ID).is_valid(v) for v in values) or len(set(values))!=len(values):
        raise AuthFailure('invalid_input','商户范围须为1至100个不重复的数字账户ID。',400)
    return list(values)
