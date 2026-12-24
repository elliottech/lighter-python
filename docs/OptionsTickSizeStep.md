# OptionsTickSizeStep


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**above_price** | **str** |  tick_size applies to limit prices strictly above this | 
**tick_size** | **str** |  | 

## Example

```python
from lighter.models.options_tick_size_step import OptionsTickSizeStep

# TODO update the JSON string below
json = "{}"
# create an instance of OptionsTickSizeStep from a JSON string
options_tick_size_step_instance = OptionsTickSizeStep.from_json(json)
# print the JSON string representation of the object
print(OptionsTickSizeStep.to_json())

# convert the object into a dict
options_tick_size_step_dict = options_tick_size_step_instance.to_dict()
# create an instance of OptionsTickSizeStep from a dict
options_tick_size_step_from_dict = OptionsTickSizeStep.from_dict(options_tick_size_step_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)


