# What the context length changes

This page belongs to [Connect a language model](../README.md#connect-a-language-model) in the README. In short: 32768 or more is best, and the number in the app should be the same as in the program that runs the model.

The context length says how much text the model can handle at once, counted in tokens: the question with everything that the app sends along, and the answer. It is set in two places. The program that runs the model decides how much really fits. The number in the app, under Settings, Language model, only tells the app about it, and should be the same.

For the Holistic Analysis and the assistant, the app keeps about half of it for thinking and the answer. The other half is for your results, findings and profile, and in the chat also for the conversation.

| | With enough room | If it gets tight |
| --- | --- | --- |
| Holistic Analysis | Knows up to 600 results with their history | The oldest results are left out, so slow trends are harder to see. The newest result of each marker always stays |
| Chat with the assistant | Also remembers the whole conversation | The oldest results are left out as well. Of the conversation, the oldest answers of the assistant go first, and your own oldest messages only after that. A note below the newest answer says so. Your last question and its answer always stay |
| Reading reports | Works from 16384 | A page may not fit, and the app says so |

- **If the app does not know the number,** it reckons with 32768 for your results, and only with 16384 for the conversation, so the assistant forgets sooner. If the program really has less, answers can fail, or some programs silently cut off the beginning.
- **If the number in the app is too high,** the same can happen. **If it is too low,** the app sends less than would fit.
- **More is not free.** A larger context needs more graphics memory and can make answers slower. If the model gets very slow or does not start, choose a smaller one.

After a change in the program, run the connection test again, or change the number in the app too.
