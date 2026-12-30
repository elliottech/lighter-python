# PortfolioScenario


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**index** | **int** |  | 
**kind** | **str** |  | 
**spot_move** | **str** |  the underlying&#39;s shocked price over its price, minus 1 (perp mark, or the spot index without a perp); null without a reference price | 
**vol_shock** | **str** |  regular scenario 3 * i + c is spot level i in vol case c; tail scenarios are vol up | 
**weight** | **str** |  tail scenario losses are multiplied by it, regular ones count in full | 
**pnl** | **str** |  value change of the system asset&#39;s perps, options and margin assets (at loan to value) in the scenario; a loss is negative | 
**weighted_loss** | **str** |  -pnl times weight, what the worst loss compares | 
**is_worst** | **bool** |  the scenario sets worst_loss | 

## Example

```python
from lighter.models.portfolio_scenario import PortfolioScenario

# TODO update the JSON string below
json = "{}"
# create an instance of PortfolioScenario from a JSON string
portfolio_scenario_instance = PortfolioScenario.from_json(json)
# print the JSON string representation of the object
print(PortfolioScenario.to_json())

# convert the object into a dict
portfolio_scenario_dict = portfolio_scenario_instance.to_dict()
# create an instance of PortfolioScenario from a dict
portfolio_scenario_from_dict = PortfolioScenario.from_dict(portfolio_scenario_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)


