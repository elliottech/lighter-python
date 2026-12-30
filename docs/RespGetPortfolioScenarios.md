# RespGetPortfolioScenarios


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**code** | **int** |  | 
**message** | **str** |  | [optional] 
**account_index** | **int** |  | 
**account_trading_mode** | **int** |  the grid is the portfolio margin one in every mode | [optional] 
**assets** | [**List[PortfolioScenarioAsset]**](PortfolioScenarioAsset.md) |  | 

## Example

```python
from lighter.models.resp_get_portfolio_scenarios import RespGetPortfolioScenarios

# TODO update the JSON string below
json = "{}"
# create an instance of RespGetPortfolioScenarios from a JSON string
resp_get_portfolio_scenarios_instance = RespGetPortfolioScenarios.from_json(json)
# print the JSON string representation of the object
print(RespGetPortfolioScenarios.to_json())

# convert the object into a dict
resp_get_portfolio_scenarios_dict = resp_get_portfolio_scenarios_instance.to_dict()
# create an instance of RespGetPortfolioScenarios from a dict
resp_get_portfolio_scenarios_from_dict = RespGetPortfolioScenarios.from_dict(resp_get_portfolio_scenarios_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)


