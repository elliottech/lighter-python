# PortfolioScenarioAsset


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**system_asset_index** | **int** |  | 
**symbol** | **str** |  | 
**worst_loss** | **str** |  portfolio_risk.assets[].worst_loss | 
**worst_loss_source** | **str** |  | 
**skew_losses** | **List[str]** |  linear and absolute skew shock, options only | 
**forward_loss** | **str** |  weighted worse forward direction summed over expiries, options only | 
**scenarios** | [**List[PortfolioScenario]**](PortfolioScenario.md) |  | 
**positions** | [**List[PortfolioScenarioPosition]**](PortfolioScenarioPosition.md) |  | 

## Example

```python
from lighter.models.portfolio_scenario_asset import PortfolioScenarioAsset

# TODO update the JSON string below
json = "{}"
# create an instance of PortfolioScenarioAsset from a JSON string
portfolio_scenario_asset_instance = PortfolioScenarioAsset.from_json(json)
# print the JSON string representation of the object
print(PortfolioScenarioAsset.to_json())

# convert the object into a dict
portfolio_scenario_asset_dict = portfolio_scenario_asset_instance.to_dict()
# create an instance of PortfolioScenarioAsset from a dict
portfolio_scenario_asset_from_dict = PortfolioScenarioAsset.from_dict(portfolio_scenario_asset_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)


