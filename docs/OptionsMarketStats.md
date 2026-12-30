# OptionsMarketStats


## Properties

Name | Type | Description | Notes
------------ | ------------- | ------------- | -------------
**market_id** | **int** |  | 
**symbol** | **str** |  | 
**underlying_symbol** | **str** |  | 
**option_type** | **str** |  | 
**strike** | **str** |  | 
**expiry_ts** | **int** |  | 
**status** | **str** |  inactive before start_timestamp | 
**best_bid_price** | **str** |  | 
**best_bid_size** | **str** |  | 
**best_ask_price** | **str** |  | 
**best_ask_size** | **str** |  | 
**mid_price** | **str** |  | 
**mark_price** | **str** |  | 
**mark_iv** | **str** |  the oracle&#39;s mark volatility, published with the mark; null without a mark | 
**bid_iv** | **str** |  | 
**ask_iv** | **str** |  | 
**delta** | **str** |  delta and vega are the oracle&#39;s, published with the mark at mark_iv; gamma, theta and rho are derived from them. All null without a mark or a forward | 
**gamma** | **str** |  | 
**theta** | **str** |  | 
**vega** | **str** |  | 
**rho** | **str** |  | 
**index_price** | **str** |  | 
**forward_price** | **str** |  | 
**settlement_estimate** | **str** |  | 
**min_price** | **str** |  min of the Black-76 order price band at the underlying&#39;s spot/vol shocks; null without one | 
**max_price** | **str** |  max of that order price band; null without one | 
**is_mark_stale** | **bool** |  no mark, or the options oracle bundle (forward_price_timestamp) older than 60s | 
**is_frozen** | **bool** |  the operator froze the book (L2UpdateMarket): orders and modifies are rejected until it is unfrozen; pushed on options_market_stats when it changes | [optional] 
**prices_ts** | **int** |  ms, min(forward, index) update time; 0 when either is missing | 
**last_trade_price** | **str** |  | 
**daily_price_change** | **float** |  | 
**daily_base_token_volume** | **float** |  | 
**daily_quote_token_volume** | **float** |  | 
**open_interest** | **str** |  | 
**open_interest_limit** | **str** |  contracts; options markets created by the operator use (1&lt;&lt;48)-1 size ticks (281474976710655, the largest the tx encodes): no per-market limit; the global types.MaxOpenInterest is (1&lt;&lt;56)-1 size ticks, larger, so it does not bind first | 
**prev_close_price** | **str** |  | 

## Example

```python
from lighter.models.options_market_stats import OptionsMarketStats

# TODO update the JSON string below
json = "{}"
# create an instance of OptionsMarketStats from a JSON string
options_market_stats_instance = OptionsMarketStats.from_json(json)
# print the JSON string representation of the object
print(OptionsMarketStats.to_json())

# convert the object into a dict
options_market_stats_dict = options_market_stats_instance.to_dict()
# create an instance of OptionsMarketStats from a dict
options_market_stats_from_dict = OptionsMarketStats.from_dict(options_market_stats_dict)
```
[[Back to Model list]](../README.md#documentation-for-models) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to README]](../README.md)


