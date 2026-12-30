# OptionsRfqLeg


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**slot** | **int** |  | 
**kind** | **str** |  | 
**market_id** | **int** |  | 
**symbol** | **str** |  | 
**market_type** | **str** |  | 
**is_ask** | **bool** |  | 
**side** | **str** |  | 
**raw_size** | **int** |  | 
**size** | **str** |  | 

## Example

```python
from lighter.models.options_rfq_leg import OptionsRfqLeg

# TODO update the JSON string below
json = "{}"
# create an instance of OptionsRfqLeg from a JSON string
options_rfq_leg_instance = OptionsRfqLeg.from_json(json)
# print the JSON string representation of the object
print(OptionsRfqLeg.to_json())

# convert the object into a dict
options_rfq_leg_dict = options_rfq_leg_instance.to_dict()
# create an instance of OptionsRfqLeg from a dict
options_rfq_leg_from_dict = OptionsRfqLeg.from_dict(options_rfq_leg_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)


