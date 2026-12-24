# PortfolioScenarioPosition


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**type** | **str** |  | 
**market_id** | **int** |  perps and options | 
**asset_id** | **int** |  margin assets | 
**symbol** | **str** |  | 
**pnl** | **List[str]** |  per scenario, in scenarios order; they sum to the scenario pnl | 

## Example

```python
from lighter.models.portfolio_scenario_position import PortfolioScenarioPosition

# TODO update the JSON string below
json = "{}"
# create an instance of PortfolioScenarioPosition from a JSON string
portfolio_scenario_position_instance = PortfolioScenarioPosition.from_json(json)
# print the JSON string representation of the object
print(PortfolioScenarioPosition.to_json())

# convert the object into a dict
portfolio_scenario_position_dict = portfolio_scenario_position_instance.to_dict()
# create an instance of PortfolioScenarioPosition from a dict
portfolio_scenario_position_from_dict = PortfolioScenarioPosition.from_dict(portfolio_scenario_position_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)


