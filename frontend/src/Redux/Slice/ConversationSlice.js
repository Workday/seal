import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";

const API_URL = import.meta.env.VITE_API_URL;
const BASE = `${API_URL}/evaluation/conversations`;

export const fetchConversations = createAsyncThunk(
  "conversations/fetchAll",
  async (_, { rejectWithValue }) => {
    try {
      const res = await axios.get(BASE);
      return res.data?.conversations ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const createConversation = createAsyncThunk(
  "conversations/create",
  async (payload, { rejectWithValue }) => {
    try {
      const res = await axios.post(BASE, payload);
      return res.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchConversation = createAsyncThunk(
  "conversations/fetchOne",
  async (conversationId, { rejectWithValue }) => {
    try {
      const res = await axios.get(`${BASE}/${conversationId}`);
      return res.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const deleteConversation = createAsyncThunk(
  "conversations/delete",
  async (conversationId, { rejectWithValue }) => {
    try {
      await axios.delete(`${BASE}/${conversationId}`);
      return conversationId;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const evaluateConversation = createAsyncThunk(
  "conversations/evaluate",
  async (conversationId, { rejectWithValue }) => {
    try {
      const res = await axios.post(`${BASE}/${conversationId}/evaluate`);
      return res.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

const initialState = {
  conversations: [],
  activeConversation: null,
  activeEvaluation: null,
  status: "idle",
  evaluating: false,
  error: null,
};

const conversationSlice = createSlice({
  name: "conversations",
  initialState,
  reducers: {
    clearActiveConversation(state) {
      state.activeConversation = null;
      state.activeEvaluation = null;
    },
    clearConversationError(state) {
      state.error = null;
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(fetchConversations.pending, (state) => {
        state.status = "loading";
      })
      .addCase(fetchConversations.fulfilled, (state, action) => {
        state.status = "succeeded";
        state.conversations = action.payload;
      })
      .addCase(fetchConversations.rejected, (state, action) => {
        state.status = "failed";
        state.error = action.payload;
      })
      .addCase(createConversation.fulfilled, (state, action) => {
        if (action.payload?.conversation_id) {
          state.conversations = [action.payload, ...state.conversations];
          state.activeConversation = action.payload;
        }
      })
      .addCase(createConversation.rejected, (state, action) => {
        state.error = action.payload;
      })
      .addCase(fetchConversation.fulfilled, (state, action) => {
        state.activeConversation = action.payload;
        state.activeEvaluation = action.payload?.last_evaluation || null;
      })
      .addCase(deleteConversation.fulfilled, (state, action) => {
        state.conversations = state.conversations.filter(
          (c) => c.conversation_id !== action.payload
        );
        if (state.activeConversation?.conversation_id === action.payload) {
          state.activeConversation = null;
          state.activeEvaluation = null;
        }
      })
      .addCase(evaluateConversation.pending, (state) => {
        state.evaluating = true;
        state.error = null;
      })
      .addCase(evaluateConversation.fulfilled, (state, action) => {
        state.evaluating = false;
        state.activeEvaluation = action.payload;
        // Update the conversation row's last_evaluation summary so the
        // list reflects the latest verdict without a refetch.
        const id = action.payload?.conversation_id;
        if (id) {
          state.conversations = state.conversations.map((c) =>
            c.conversation_id === id
              ? { ...c, last_evaluation: { summary: action.payload.summary } }
              : c
          );
        }
      })
      .addCase(evaluateConversation.rejected, (state, action) => {
        state.evaluating = false;
        state.error = action.payload;
      });
  },
});

export const { clearActiveConversation, clearConversationError } =
  conversationSlice.actions;
export default conversationSlice.reducer;
