# OptionsRiskParams


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**call_max_spot_req_im** | **str** |  | 
**call_min_spot_req_im** | **str** |  | 
**call_spot_req_mm** | **str** |  | 
**put_max_spot_req_im** | **str** |  | 
**put_max_strike_req_im** | **str** |  | 
**put_spot_req_mm** | **str** |  | 
**put_strike_req_mm** | **str** |  | 
**unpaired_scale_im** | **str** |  | 
**unpaired_scale_mm** | **str** |  | 
**liquidation_fee** | **str** |  | 

## Example

```python
from lighter.models.options_risk_params import OptionsRiskParams

# TODO update the JSON string below
json = "{}"
# create an instance of OptionsRiskParams from a JSON string
options_risk_params_instance = OptionsRiskParams.from_json(json)
# print the JSON string representation of the object
print(OptionsRiskParams.to_json())

# convert the object into a dict
options_risk_params_dict = options_risk_params_instance.to_dict()
# create an instance of OptionsRiskParams from a dict
options_risk_params_from_dict = OptionsRiskParams.from_dict(options_risk_params_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)


