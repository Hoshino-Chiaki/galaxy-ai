"""Inventory operations accept business selectors, never SQL or account overrides."""
from jsonschema import Draft202012Validator
from ..excel.schema import SOURCE, normalize as source_normalize
from ..registry import ToolError

ID={'type':'string','pattern':r'^[0-9]{1,100}$'}
TEXT={'type':'string','minLength':1,'maxLength':128,'pattern':r'^[^\x00-\x1f\x7f]+$'}
INPUT={'type':'object','oneOf':[
 {'type':'object','properties':{'action':{'const':'organizations'}},'required':['action'],'additionalProperties':False},
 {'type':'object','properties':{'action':{'const':'search'},'terms':{'type':'array','minItems':1,'maxItems':100,'items':TEXT},
   'limit_per_term':{'type':'integer','minimum':1,'maximum':100}},'required':['action','terms'],'additionalProperties':False},
 {'type':'object','properties':{'action':{'const':'query'},
   'product_ids':{'type':'array','minItems':1,'maxItems':5000,'items':ID},
   'barcodes':{'type':'array','minItems':1,'maxItems':5000,'items':TEXT},'source':SOURCE,
   'product_id_column':TEXT,'barcode_column':TEXT,
   'organization_ids':{'type':'array','minItems':1,'maxItems':200,'items':ID},
   'include_descendants':{'type':'boolean'},'include_zero':{'type':'boolean'}},
  'required':['action','organization_ids'],'oneOf':[{'required':['product_ids']},{'required':['barcodes']},{'required':['source']}],
  'additionalProperties':False}]}

def normalize(value):
    if not isinstance(value,dict) or not Draft202012Validator(INPUT).is_valid(value):
        raise ToolError('invalid_input','请使用organizations、search或query；批量库存必填organization_ids，并只传product_ids、barcodes或本人source文件之一，不接受SQL、凭证或他人身份。')
    if 'source' in value:
        source_normalize({'source':value['source']},'inspect')
        if ('product_id_column' in value)==('barcode_column' in value):
            raise ToolError('invalid_input','文件输入须明确product_id_column或barcode_column其中一个。')
    elif 'product_id_column' in value or 'barcode_column' in value:
        raise ToolError('invalid_input','列名参数只用于source文件。')
    return dict(value)
