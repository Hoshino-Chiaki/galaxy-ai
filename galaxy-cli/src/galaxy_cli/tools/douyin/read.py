from ...douyin import INPUTS, OUTPUT, DESCRIPTIONS, invoke


def register(registry):
    for name, input_schema in INPUTS.items():
        registry.register(name='douyin.' + name, category='douyin',
                          description=DESCRIPTIONS[name], input_schema=input_schema,
                          output_schema=OUTPUT, handler=lambda arguments, name=name: invoke(name, arguments))
