import os
import re
import ast
from typing import Any

from pydantic import BaseModel, Field

from langchain_community.vectorstores import FAISS
from langchain.agents.agent_toolkits import create_retriever_tool
from langchain_community.agent_toolkits import SQLDatabaseToolkit
from langchain.tools import BaseTool


class GeoCodingTool(BaseTool):
    name = "google_maps_geocoding"
    description = "Useful for converting addresses into geographic coordinates"
    # args_schema = DirectionsInput
    client: Any = None  # a googlemaps.Client, or a stand-in with the same geocode method

    def _run(self, address):
        try:
            geocode_result = self.client.geocode(address)
            if geocode_result:
                location = geocode_result[0]["geometry"]["location"]
                print("--- GEOCODING TOOL ---")
                print(address)
                print(location)
                print("--- GEOCODING TOO END ---")
                return f'The coordinates for the address {address} are {location["lat"]}, {location["lng"]}.'
            return "Unable to find the coordinates for the specific address."
        except Exception as e:
            return f"An error occured while fetching coordinates: {str(e)}"

class DirectionsInput(BaseModel):
    origin: str = Field(..., description="The starting point address or coordinates")
    destination: str = Field(..., description="The destination point or coordinates")

class DirectionsTool(BaseTool):
    name = "google_maps_directions"
    description = "Useful for finding travel distances and directions between two locations"
    args_schema = DirectionsInput
    client: Any = None  # a googlemaps.Client, or a stand-in with the same directions method

    def _run(self, origin, destination):
        try:
            print("DIRECTIONS API: ", origin, destination)
            directions_result = self.client.directions(origin, destination, mode="driving")
            if directions_result:
                distance = directions_result[0]["legs"][0]["distance"]["text"]
                duration = directions_result[0]["legs"][0]["duration"]["text"]
                return f"The travel distance from {origin} to {destination} is {distance}, and it takes approximately {duration} by car"
            return "Unable to find directions between the specified locations."
        except Exception as e:
            return f"An error occured while fetching directions: {str(e)}"

# def query_as_list(db, query):
#     res = db.run(query)
#     return ast.literal_eval(res)[0]

def query_as_list(db, query):
    res = db.run(query)
    res = [el for sub in ast.literal_eval(res) for el in sub if el]
    res = [re.sub(r"\b\d+\b", "", string).strip() for string in res]
    return list(set(res))

def setup_tools(db, llm, embeddings=None, maps_client=None):
    """Build the agent's tools.

    Without arguments, the embeddings come from OpenAI and the maps client from
    Google Maps with GPLACES_API_KEY. Demo mode and tests pass offline stand-ins.
    """
    if embeddings is None:
        from langchain_openai import OpenAIEmbeddings

        embeddings = OpenAIEmbeddings()
    if maps_client is None:
        from googlemaps import Client as GoogleMaps

        maps_client = GoogleMaps(os.getenv("GPLACES_API_KEY"))

    addresses = query_as_list(db, "SELECT address FROM core_condobuilding")
    alt_names = query_as_list(db, "SELECT alt_name FROM core_condobuilding")
    vector_db = FAISS.from_texts(alt_names + addresses, embeddings)
    retriever = vector_db.as_retriever(search_kwargs={"k":5})
    description = """Use to look up values to filter on. Input is an approximate spelling of the proper noun, output is a valid proper nouns. Use the most similar to the search"""
    retriever_tool = create_retriever_tool(
        retriever,
        name="search_proper_nouns",
        description=description)
    toolkit = SQLDatabaseToolkit(db=db, llm=llm)
    tools = toolkit.get_tools()
    tools.append(retriever_tool)
    tools.append(GeoCodingTool(client=maps_client))
    tools.append(DirectionsTool(client=maps_client))

    return tools
