KREUU – System Architecture Explained

1. Introduction

KREUU is an AI-powered collaborative communication platform that allows people and AI assistants to interact within shared conversations.

The system architecture illustrates how KREUU connects messaging platforms such as WhatsApp, Telegram, and Slack to one central AI engine.

Rather than building separate AI systems for each messaging platform, KREUU uses one central intelligence system to receive messages, understand conversations, process requests, and deliver responses.

This document explains the different components of the architecture and how they work together.

2. Understanding the System Architecture

The architecture is divided into seven major sections.

2.1 External Messaging Platforms

These are the communication platforms through which people interact with KREUU.

WhatsApp (Meta Business API)

Allows users to interact with KREUU through WhatsApp.

Receives messages and mentions from supported conversations.

Delivers AI-generated responses back to users.

Telegram (Bot API)

Allows users to add the KREUU bot to Telegram groups.

Receives questions, commands, and messages.

Sends responses back into the group.

Slack (Slack API)

Connects KREUU to Slack workspaces.

Allows team members to mention KREUU, ask questions, and request assistance.

Delivers AI responses within Slack conversations.

In simple terms, these platforms are the different places where people can communicate with KREUU.

2.2 KREUU Connect - Integration Layer

KREUU Connect acts as the bridge between external messaging platforms and the main KREUU system. Its responsibility is to ensure that messages coming from different platforms can be understood and processed by the same AI engine.

It contains the following components:

WhatsApp Adapter: Receives and sends messages specifically for WhatsApp.

Telegram Adapter: Handles communication between KREUU and Telegram.

Slack Adapter: Handles communication between KREUU and Slack.

Webhook Handler: Receives incoming notifications and messages from the external platforms and passes them into the system.

Message Normalisation and Routing: Different platforms structure their messages differently. This component converts incoming messages into a common format that KREUU can understand. It also helps determine where messages should go and which platform should receive the response.

In simple terms, KREUU Connect allows three different messaging platforms to communicate with one central system.

2.3 KREUU Backend - FastAPI

The backend is responsible for managing the main operations of KREUU. It acts as the control centre between the messaging integrations, AI engine, and database.

It contains five major components:

API Gateway: The main entry point through which applications and integrations communicate with KREUU. It receives requests and directs them to the appropriate services.

Authentication and Authorisation: Checks who is accessing the system and whether they have permission to perform a particular action. For example, it helps ensure that unauthorised users cannot access private group conversations.

Conversation Manager: Manages conversations, groups, and messages. It identifies which group a message belongs to and helps maintain the conversation history.

Context Manager: Provides the AI with relevant information from previous conversations. For example, if a team discussed a business idea yesterday, KREUU can retrieve relevant information from that discussion when answering a related question today.

Permission Manager: Controls what information the AI can access and what actions it is allowed to perform. For example, information from one private group should not automatically become available to another group.

2.4 KREUU Core - AI Collaboration Engine

This is the brain of the entire KREUU platform. It is responsible for processing requests, coordinating AI operations, and generating responses.

It contains four major components:

AI Orchestrator - LangGraph: Coordinates how AI tasks are performed. It determines the steps required to complete a request and can coordinate multiple AI agents when advanced collaboration is introduced. For example, when a team requests an analysis of a business idea, the orchestrator could coordinate research, analysis, and review tasks.

Agent Manager: Manages specialised AI assistants. In the future, KREUU could have different agents responsible for research, writing, analysis, fact-checking, and other tasks.

AI Model Router: Determines which AI model should handle a particular request. For example, KREUU could use GPT for one task, Claude for another, or Gemini for a different task, depending on the selected model and the requirements.

Response Generator: Combines the results of AI processing into a response that can be delivered to the user.

In simple terms, KREUU Core is responsible for understanding requests, coordinating AI capabilities, and producing useful answers.

2.5 External AI Providers

KREUU does not need to create its own AI models. Instead, it connects to existing AI providers through their APIs.

The proposed providers include:

OpenAI GPT: Provides language understanding, reasoning, and response generation.

Google Gemini: Provides AI capabilities that KREUU can access through Google's API.

Anthropic Claude: Provides another AI model option for reasoning, writing, and other tasks.

These providers supply the intelligence, while KREUU manages how that intelligence is used in collaborative conversations.

2.6 Data and Background Services

This section contains the technologies responsible for storing information and handling operations that may take additional time.

PostgreSQL Database: Stores important platform information, including:

User accounts.

Groups and conversations.

Message history.

AI configurations.

Permissions and settings.

Redis Cache: Stores temporary information that needs to be accessed quickly. It can help manage temporary conversation state, caching, and communication between background services.

Celery Workers: Handle tasks that should run in the background rather than making users wait for the main application. For example, lengthy research tasks, scheduled processing, and other time-consuming operations can be handled by background workers.

2.7 Future KREUU Products

This section represents the products we intend to develop as KREUU expands.

KREUU Web Dashboard: A web-based interface where users can manage their accounts, conversations, AI preferences, integrations, and other platform settings.

KREUU Messenger: Our own standalone messaging application. Users will be able to create groups, communicate with one another, and invite AI assistants directly into their conversations.

Both products will connect to the same KREUU backend and AI engine.

3. How Everything Works Together

Consider a practical example.

A group of five people is discussing a business idea on Telegram. One member asks:

@KREUU, analyse this business idea and identify its potential weaknesses.

The following process takes place:

Telegram receives the message and forwards it to KREUU.

KREUU Connect receives the message through its Telegram integration.

The message is converted into KREUU's standard message format.

The backend identifies the user, group, and relevant conversation history.

The Permission Manager checks whether the AI is allowed to access the required information.

KREUU Core processes the request.

The AI Orchestrator coordinates the necessary AI operations.

The selected AI model generates an analysis.

The Response Generator prepares the final response.

KREUU Connect sends the response back to the original Telegram group.

The same central AI engine can support requests from WhatsApp and Slack, subject to the capabilities and access restrictions of each platform.

4. Why This Architecture Matters

This architecture allows KREUU to:

Support multiple messaging platforms through one central AI engine.

Maintain relevant conversation context.

Allow multiple people to interact with one AI assistant.

Introduce different AI models as the platform develops.

Expand into multiple specialised AI agents.

Protect conversations through access permissions.

Introduce its own standalone messaging application without rebuilding the AI engine.

5. Conclusion

KREUU is designed around one central AI collaboration engine connected to multiple communication platforms.

KREUU Connect handles external messaging integrations, the backend manages users and conversations, and KREUU Core coordinates AI operations and generates responses.

The external AI providers supply the intelligence, while PostgreSQL, Redis, and Celery support data storage and background processing.

Ultimately, the architecture allows KREUU to bring people and AI together in shared conversations, whether users access the platform through WhatsApp, Telegram, Slack, or the future KREUU Messenger.

The central idea is simple: One KREUU AI engine, multiple communication platforms, and one shared collaboration experience.
