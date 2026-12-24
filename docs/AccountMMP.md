# AccountMMP


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**system_asset_index** | **int** |  | 
**symbol** | **str** |  | 
**enabled** | **bool** |  | 
**version** | **int** |  | 
**frozen** | **bool** |  | 
**frozen_until** | **int** |  | 
**window_ms** | **int** |  | 
**frozen_time_ms** | **int** |  | 
**qty_limit** | **str** |  | 
**net_delta_limit** | **str** |  | 
**abs_delta_limit** | **str** |  | 
**net_vega_limit** | **str** |  | 
**abs_vega_limit** | **str** |  | 
**qty_usage** | **str** |  | 
**net_delta_usage** | **str** |  | 
**abs_delta_usage** | **str** |  | 
**net_vega_usage** | **str** |  | 
**abs_vega_usage** | **str** |  | 
**transaction_time** | **int** |  | 

## Example

```python
from lighter.models.account_mmp import AccountMMP

# TODO update the JSON string below
json = "{}"
# create an instance of AccountMMP from a JSON string
account_mmp_instance = AccountMMP.from_json(json)
# print the JSON string representation of the object
print(AccountMMP.to_json())

# convert the object into a dict
account_mmp_dict = account_mmp_instance.to_dict()
# create an instance of AccountMMP from a dict
account_mmp_from_dict = AccountMMP.from_dict(account_mmp_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)


