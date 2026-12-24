# lighter.OptionsApi

All URIs are relative to *https://mainnet.zklighter.elliot.ai*

Method | HTTP request | Description
------------- | ------------- | -------------
[**options_expiries**](OptionsApi.md#options_expiries) | **GET** /api/v1/optionsExpiries | optionsExpiries
[**options_underlyings**](OptionsApi.md#options_underlyings) | **GET** /api/v1/optionsUnderlyings | optionsUnderlyings
[**portfolio_scenarios**](OptionsApi.md#portfolio_scenarios) | **GET** /api/v1/portfolioScenarios | portfolioScenarios
[**trading_mode_preview**](OptionsApi.md#trading_mode_preview) | **GET** /api/v1/tradingModePreview | tradingModePreview


# **options_expiries**
> RespGetOptionsExpiries options_expiries(symbol=symbol, expiry_ts=expiry_ts, market_ids=market_ids, status=status, cursor=cursor, limit=limit)

optionsExpiries

Get options expiries with every call and put market and its stats. status defaults to active (not yet settled). market_ids accepts up to 50 comma-separated positive IDs, returns each related expiry once with all its markets, and cannot be combined with symbol, expiry_ts, status or cursor. Active and all sort by expiry ascending, settled descending; cursor is the opaque next_cursor of the previous page.

### Example


```python
import lighter
from lighter.models.resp_get_options_expiries import RespGetOptionsExpiries
from lighter.rest import ApiException
from pprint import pprint

# Defining the host is optional and defaults to https://mainnet.zklighter.elliot.ai
# See configuration.py for a list of all supported configuration parameters.
configuration = lighter.Configuration(
    host = "https://mainnet.zklighter.elliot.ai"
)


# Enter a context with an instance of the API client
async with lighter.ApiClient(configuration) as api_client:
    # Create an instance of the API class
    api_instance = lighter.OptionsApi(api_client)
    symbol = 'symbol_example' # str |  (optional)
    expiry_ts = 56 # int |  ms (optional)
    market_ids = 'market_ids_example' # str |  comma-separated positive IDs, max 50 (optional)
    status = active # str |  (optional) (default to active)
    cursor = 'cursor_example' # str |  opaque, from next_cursor (optional)
    limit = 56 # int |  (optional)

    try:
        # optionsExpiries
        api_response = await api_instance.options_expiries(symbol=symbol, expiry_ts=expiry_ts, market_ids=market_ids, status=status, cursor=cursor, limit=limit)
        print("The response of OptionsApi->options_expiries:\n")
        pprint(api_response)
    except Exception as e:
        print("Exception when calling OptionsApi->options_expiries: %s\n" % e)
```



### Parameters


Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **symbol** | **str**|  | [optional] 
 **expiry_ts** | **int**|  ms | [optional] 
 **market_ids** | **str**|  comma-separated positive IDs, max 50 | [optional] 
 **status** | **str**|  | [optional] [default to active]
 **cursor** | **str**|  opaque, from next_cursor | [optional] 
 **limit** | **int**|  | [optional] 

### Return type

[**RespGetOptionsExpiries**](RespGetOptionsExpiries.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

### HTTP response details

| Status code | Description | Response headers |
|-------------|-------------|------------------|
**200** | A successful response. |  -  |
**400** | Bad request |  -  |

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **options_underlyings**
> RespGetOptionsUnderlyings options_underlyings(symbol=symbol)

optionsUnderlyings

Get options underlyings with their index price and standard-margin risk parameters

### Example


```python
import lighter
from lighter.models.resp_get_options_underlyings import RespGetOptionsUnderlyings
from lighter.rest import ApiException
from pprint import pprint

# Defining the host is optional and defaults to https://mainnet.zklighter.elliot.ai
# See configuration.py for a list of all supported configuration parameters.
configuration = lighter.Configuration(
    host = "https://mainnet.zklighter.elliot.ai"
)


# Enter a context with an instance of the API client
async with lighter.ApiClient(configuration) as api_client:
    # Create an instance of the API class
    api_instance = lighter.OptionsApi(api_client)
    symbol = 'symbol_example' # str |  (optional)

    try:
        # optionsUnderlyings
        api_response = await api_instance.options_underlyings(symbol=symbol)
        print("The response of OptionsApi->options_underlyings:\n")
        pprint(api_response)
    except Exception as e:
        print("Exception when calling OptionsApi->options_underlyings: %s\n" % e)
```



### Parameters


Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **symbol** | **str**|  | [optional] 

### Return type

[**RespGetOptionsUnderlyings**](RespGetOptionsUnderlyings.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

### HTTP response details

| Status code | Description | Response headers |
|-------------|-------------|------------------|
**200** | A successful response. |  -  |
**400** | Bad request |  -  |

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **portfolio_scenarios**
> RespGetPortfolioScenarios portfolio_scenarios(account_index)

portfolioScenarios

Get the portfolio margin scenario grid of an account: per system asset, the P/L of every shock scenario the engine uses for the portfolio margin requirement, the worst one, and each position's share. Accounts not in portfolio mode get the grid they would have in it.

### Example


```python
import lighter
from lighter.models.resp_get_portfolio_scenarios import RespGetPortfolioScenarios
from lighter.rest import ApiException
from pprint import pprint

# Defining the host is optional and defaults to https://mainnet.zklighter.elliot.ai
# See configuration.py for a list of all supported configuration parameters.
configuration = lighter.Configuration(
    host = "https://mainnet.zklighter.elliot.ai"
)


# Enter a context with an instance of the API client
async with lighter.ApiClient(configuration) as api_client:
    # Create an instance of the API class
    api_instance = lighter.OptionsApi(api_client)
    account_index = 56 # int | 

    try:
        # portfolioScenarios
        api_response = await api_instance.portfolio_scenarios(account_index)
        print("The response of OptionsApi->portfolio_scenarios:\n")
        pprint(api_response)
    except Exception as e:
        print("Exception when calling OptionsApi->portfolio_scenarios: %s\n" % e)
```



### Parameters


Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **account_index** | **int**|  | 

### Return type

[**RespGetPortfolioScenarios**](RespGetPortfolioScenarios.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

### HTTP response details

| Status code | Description | Response headers |
|-------------|-------------|------------------|
**200** | A successful response. |  -  |
**400** | Bad request |  -  |

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

# **trading_mode_preview**
> RespGetTradingModePreview trading_mode_preview(account_index, target_mode)

tradingModePreview

Preview a switch between unified (standard margin) and portfolio margin: the account's value, requirements and available balance in the target mode, whether it meets the initial margin there, and what the engine's switch checks would reject.

### Example


```python
import lighter
from lighter.models.resp_get_trading_mode_preview import RespGetTradingModePreview
from lighter.rest import ApiException
from pprint import pprint

# Defining the host is optional and defaults to https://mainnet.zklighter.elliot.ai
# See configuration.py for a list of all supported configuration parameters.
configuration = lighter.Configuration(
    host = "https://mainnet.zklighter.elliot.ai"
)


# Enter a context with an instance of the API client
async with lighter.ApiClient(configuration) as api_client:
    # Create an instance of the API class
    api_instance = lighter.OptionsApi(api_client)
    account_index = 56 # int | 
    target_mode = 56 # int |  Unified:1, UnifiedPortfolio:2

    try:
        # tradingModePreview
        api_response = await api_instance.trading_mode_preview(account_index, target_mode)
        print("The response of OptionsApi->trading_mode_preview:\n")
        pprint(api_response)
    except Exception as e:
        print("Exception when calling OptionsApi->trading_mode_preview: %s\n" % e)
```



### Parameters


Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **account_index** | **int**|  | 
 **target_mode** | **int**|  Unified:1, UnifiedPortfolio:2 | 

### Return type

[**RespGetTradingModePreview**](RespGetTradingModePreview.md)

### Authorization

No authorization required

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

### HTTP response details

| Status code | Description | Response headers |
|-------------|-------------|------------------|
**200** | A successful response. |  -  |
**400** | Bad request |  -  |

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)

