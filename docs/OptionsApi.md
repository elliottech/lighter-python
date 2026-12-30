# lighter.OptionsApi

All URIs are relative to *https://mainnet.zklighter.elliot.ai*

Method | HTTP request | Description
------------- | ------------- | -------------
[**options_expiries**](OptionsApi.md#options_expiries) | **GET** /api/v1/optionsExpiries | optionsExpiries
[**options_rfq**](OptionsApi.md#options_rfq) | **GET** /api/v1/optionsRfq | optionsRfq
[**options_rfq_history**](OptionsApi.md#options_rfq_history) | **GET** /api/v1/optionsRfqHistory | optionsRfqHistory
[**options_rfqs**](OptionsApi.md#options_rfqs) | **GET** /api/v1/optionsRfqs | optionsRfqs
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

# **options_rfq**
> RespGetOptionsRfq options_rfq(account_index, rfq_index=rfq_index, authorization=authorization, auth=auth)

optionsRfq

Get one native options RFQ (tx types 64-66), or the account's active one when rfq_index is omitted (rfq is null when it has none). The requester sees every live quote on its RFQ. A directed RFQ is seen by its recipient only, whitelisted or not; an open RFQ by the whitelisted makers. Both see only their own quotes; to anyone else the RFQ reads as not active (22109). Quotes are package totals in 1e-6 USDC, best first, expired quotes left out. Identities are hidden: account_index is only shown to its own account. An rfq_index that is not active gets 22109.

### Example


```python
import lighter
from lighter.models.resp_get_options_rfq import RespGetOptionsRfq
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
    rfq_index = 56 # int |  omitted: the account's active RFQ (optional)
    authorization = 'authorization_example' # str |  made for client libraries, if you are using postman or curl, you can pass it in the header (optional)
    auth = 'auth_example' # str |  made for client libraries, if you are using postman or curl, you can pass it in the header (optional)

    try:
        # optionsRfq
        api_response = await api_instance.options_rfq(account_index, rfq_index=rfq_index, authorization=authorization, auth=auth)
        print("The response of OptionsApi->options_rfq:\n")
        pprint(api_response)
    except Exception as e:
        print("Exception when calling OptionsApi->options_rfq: %s\n" % e)
```



### Parameters


Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **account_index** | **int**|  | 
 **rfq_index** | **int**|  omitted: the account&#39;s active RFQ | [optional] 
 **authorization** | **str**|  made for client libraries, if you are using postman or curl, you can pass it in the header | [optional] 
 **auth** | **str**|  made for client libraries, if you are using postman or curl, you can pass it in the header | [optional] 

### Return type

[**RespGetOptionsRfq**](RespGetOptionsRfq.md)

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

# **options_rfq_history**
> RespGetOptionsRfqHistory options_rfq_history(account_index, cursor=cursor, limit=limit, authorization=authorization, auth=auth)

optionsRfqHistory

Get the account's native options RFQ requests, cancels and executions, newest first (kept 90 days). An execution's result is executed, quote_cancelled (the quote was removed, the RFQ stays open, nothing traded) or rfq_cancelled (the RFQ was cleared, nothing traded); a failed transaction has status failed and no execution. cursor is the next_cursor of the previous page.

### Example


```python
import lighter
from lighter.models.resp_get_options_rfq_history import RespGetOptionsRfqHistory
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
    cursor = 'cursor_example' # str |  (optional)
    limit = 50 # int |  (optional) (default to 50)
    authorization = 'authorization_example' # str |  made for client libraries, if you are using postman or curl, you can pass it in the header (optional)
    auth = 'auth_example' # str |  made for client libraries, if you are using postman or curl, you can pass it in the header (optional)

    try:
        # optionsRfqHistory
        api_response = await api_instance.options_rfq_history(account_index, cursor=cursor, limit=limit, authorization=authorization, auth=auth)
        print("The response of OptionsApi->options_rfq_history:\n")
        pprint(api_response)
    except Exception as e:
        print("Exception when calling OptionsApi->options_rfq_history: %s\n" % e)
```



### Parameters


Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **account_index** | **int**|  | 
 **cursor** | **str**|  | [optional] 
 **limit** | **int**|  | [optional] [default to 50]
 **authorization** | **str**|  made for client libraries, if you are using postman or curl, you can pass it in the header | [optional] 
 **auth** | **str**|  made for client libraries, if you are using postman or curl, you can pass it in the header | [optional] 

### Return type

[**RespGetOptionsRfqHistory**](RespGetOptionsRfqHistory.md)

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

# **options_rfqs**
> RespGetOptionsRfqs options_rfqs(account_index, system_asset_index=system_asset_index, symbol=symbol, cursor=cursor, limit=limit, authorization=authorization, auth=auth)

optionsRfqs

Get the native options RFQs the account may see, newest first: its own, the RFQs directed to it, and, for a whitelisted maker, the open ones. An account that is not a maker gets 200 with its own and the RFQs directed to it. Each RFQ shows only the account's own quotes, except on its own RFQ. Filter by system_asset_index or symbol; cursor is the next_cursor of the previous page, empty on the last.

### Example


```python
import lighter
from lighter.models.resp_get_options_rfqs import RespGetOptionsRfqs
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
    system_asset_index = 56 # int |  (optional)
    symbol = 'symbol_example' # str |  (optional)
    cursor = 'cursor_example' # str |  (optional)
    limit = 50 # int |  (optional) (default to 50)
    authorization = 'authorization_example' # str |  made for client libraries, if you are using postman or curl, you can pass it in the header (optional)
    auth = 'auth_example' # str |  made for client libraries, if you are using postman or curl, you can pass it in the header (optional)

    try:
        # optionsRfqs
        api_response = await api_instance.options_rfqs(account_index, system_asset_index=system_asset_index, symbol=symbol, cursor=cursor, limit=limit, authorization=authorization, auth=auth)
        print("The response of OptionsApi->options_rfqs:\n")
        pprint(api_response)
    except Exception as e:
        print("Exception when calling OptionsApi->options_rfqs: %s\n" % e)
```



### Parameters


Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **account_index** | **int**|  | 
 **system_asset_index** | **int**|  | [optional] 
 **symbol** | **str**|  | [optional] 
 **cursor** | **str**|  | [optional] 
 **limit** | **int**|  | [optional] [default to 50]
 **authorization** | **str**|  made for client libraries, if you are using postman or curl, you can pass it in the header | [optional] 
 **auth** | **str**|  made for client libraries, if you are using postman or curl, you can pass it in the header | [optional] 

### Return type

[**RespGetOptionsRfqs**](RespGetOptionsRfqs.md)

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

