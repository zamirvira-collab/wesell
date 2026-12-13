from scenarios import Scenarios, Workflows, API
import json
class Fixture(Scenarios,Workflows):
    pass
case=Fixture('test_stage_tools')
try:
    case.setUp()
    pages={'shopper':case.client.get('/ai-tools').text}
    case.dealer()
    pages['dealer']=case.client.get('/dealer?view=ai').text
    pages['inventory']=[case.client.get(API+'inventory?page='+str(i)).json for i in [1,2]]
    print(json.dumps(pages))
finally:
    case.doCleanups()
