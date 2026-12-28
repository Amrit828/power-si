/** One local, schema-constrained inference. No networking, credentials or tools in this worker. */
import {readFileSync} from 'node:fs';
import {getLlama, LlamaChatSession, QwenChatWrapper} from 'node-llama-cpp';

const {system,prompt,schema} = JSON.parse(readFileSync(0,'utf8'));
const llama = await getLlama({gpu:false,build:'never',progressLogs:false});
try {
  const model = await llama.loadModel({modelPath:process.argv[2],gpuLayers:0});
  const context = await model.createContext({contextSize:3072,threads:6});
  const session = new LlamaChatSession({
    contextSequence:context.getSequence(),chatWrapper:new QwenChatWrapper({thoughts:'discourage'}),
    systemPrompt:system
  });
  const grammar=await llama.createGrammarForJsonSchema(schema);
  const result=await session.prompt(prompt,{grammar,temperature:0,seed:17,maxTokens:160});
  console.log(JSON.stringify(grammar.parse(result)));
} finally {await llama.dispose()}
