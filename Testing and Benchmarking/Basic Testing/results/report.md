# Voice benchmark report

Result files: `strands_20261213_173723.json`, `pipecat_20261213_175958.json`

## Summary

| Metric | strands (amazon.nova-2-5-sonic) | pipecat (amazon.nova-2-5-sonic) |
|---|---|---|
| Turns passed | 14/14 | 14/14 |
| Errors / timeouts | 0 | 0 |
| Tool-call accuracy | 1.0 | 1.0 |
| Mean word error rate | 0.0 | 0.0 |
| Time to first audio p50 | 1.29 s | 1.19 s |
| Time to first audio p95 | 1.67 s | 1.57 s |
| Mean response length (words) | 20.6 | 15.5 |

## Per scenario

| Scenario | Backend | Pass | TTFA | WER | Tools called | Words | Response |
|---|---|---|---|---|---|---|---|
| tool_time | strands | yes | 1.109 s | 0.0 | get_current_time | 15 | It is five thirty six in the evening on Sunday, December thirteenth, twenty twenty six. |
| tool_time | strands | yes | 1.134 s | 0.0 | get_current_time | 15 | It is five thirty six in the evening on Sunday, December thirteenth, twenty twenty six. |
| tool_joke | strands | yes | 1.482 s | 0.0 | tell_joke | 10 | Why don't scientists trust atoms?  Because they make up everything! |
| tool_joke | strands | yes | 1.596 s | 0.0 | tell_joke | 14 | Why did the scarecrow win an award?  Because he was outstanding in his field! |
| tool_fact | strands | yes | 1.373 s | 0.0 | get_fun_fact | 22 | Did you know that a group of flamingos is called a flamboyance?  It is such a perfect name |
| tool_fact | strands | yes | 1.351 s | 0.0 | get_fun_fact | 17 | Did you know that octopuses have three hearts and blue blood? Nature certainly has some wi |
| tool_end | strands | yes | 0.882 s | 0.0 | end_conversation | 10 | It was lovely chatting with you. Have a wonderful day! |
| tool_end | strands | yes | 0.909 s | 0.0 | end_conversation | 11 | It was lovely chatting with you. Have a wonderful day, goodbye. |
| no_tool_geo | strands | yes | 0.981 s | 0.0 | - | 6 | The capital of France is Paris. |
| no_tool_geo | strands | yes | 1.029 s | 0.0 | - | 6 | The capital of France is Paris. |
| no_tool_chat | strands | yes | 1.709 s | 0.0 | - | 30 | I am sorry to hear that. Hopefully you can put your feet up and relax now that you are hom |
| no_tool_chat | strands | yes | 1.652 s | 0.0 | - | 31 | I am sorry to hear that. Hopefully you can put your feet up and relax now. Would you like  |
| brevity | strands | yes | 1.264 s | 0.0 | - | 60 | Airplanes stay up thanks to lift, which is created as air moves faster over the curved top |
| brevity | strands | yes | 1.312 s | 0.0 | - | 42 | Airplanes stay up thanks to four forces working together. Lift is created by the shape of  |
| tool_time | pipecat | yes | 1.061 s | 0.0 | get_current_time | 13 | It is five fifty two PM on Sunday, December thirteenth, twenty twenty six. |
| tool_time | pipecat | yes | 1.057 s | 0.0 | get_current_time | 15 | It is five fifty two in the evening on Sunday, December thirteenth, twenty twenty six. |
| tool_joke | pipecat | yes | 1.48 s | 0.0 | tell_joke | 10 | Why don't scientists trust atoms?  Because they make up everything! |
| tool_joke | pipecat | yes | 1.482 s | 0.0 | tell_joke | 10 | Why don't scientists trust atoms?  Because they make up everything! |
| tool_fact | pipecat | yes | 1.406 s | 0.0 | get_fun_fact | 28 | Did you know that the shortest war in history lasted only thirty eight to forty five minut |
| tool_fact | pipecat | yes | 1.368 s | 0.0 | get_fun_fact | 18 | Did you know that octopuses have three hearts and blue blood? It is pretty wild to think a |
| tool_end | pipecat | yes | 0.806 s | 0.0 | end_conversation | 7 | Goodbye! It was lovely chatting with you. |
| tool_end | pipecat | yes | 0.823 s | 0.0 | end_conversation | 7 | Goodbye! It was lovely chatting with you. |
| no_tool_geo | pipecat | yes | 0.982 s | 0.0 | - | 6 | The capital of France is Paris. |
| no_tool_geo | pipecat | yes | 0.948 s | 0.0 | - | 6 | The capital of France is Paris. |
| no_tool_chat | pipecat | yes | 1.547 s | 0.0 | - | 16 | I am sorry to hear that. Hopefully you can put your feet up and relax now. |
| no_tool_chat | pipecat | yes | 1.615 s | 0.0 | - | 23 | I am sorry to hear that. Do you want to vent about it, or would you prefer a distraction t |
| brevity | pipecat | yes | 1.23 s | 0.0 | - | 29 | Airplanes stay in the air thanks to lift, which is created when air moves faster over the  |
| brevity | pipecat | yes | 1.159 s | 0.0 | - | 29 | Airplanes stay in the air thanks to lift, which is created when air moves faster over the  |
