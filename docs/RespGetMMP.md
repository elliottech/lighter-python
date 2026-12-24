# RespGetMMP


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**code** | **int** |  | 
**message** | **str** |  | [optional] 
**mmp** | [**List[AccountMMP]**](AccountMMP.md) |  | 

## Example

```python
from lighter.models.resp_get_mmp import RespGetMMP

# TODO update the JSON string below
json = "{}"
# create an instance of RespGetMMP from a JSON string
resp_get_mmp_instance = RespGetMMP.from_json(json)
# print the JSON string representation of the object
print(RespGetMMP.to_json())

# convert the object into a dict
resp_get_mmp_dict = resp_get_mmp_instance.to_dict()
# create an instance of RespGetMMP from a dict
resp_get_mmp_from_dict = RespGetMMP.from_dict(resp_get_mmp_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)


