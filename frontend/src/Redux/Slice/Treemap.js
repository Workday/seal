// src/store/treeMapSlice.js
import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";

const API_URL = import.meta.env.VITE_API_URL;


export const fetchTreeMapData = createAsyncThunk(
  "treeMap/fetchTreeMapData",
  async (payload) => {
    try {
      let response = await axios.post(
        `${API_URL}/groundtruth_generation/treemap`,
        payload
      );
      return response.data;

    } catch (error) {
      console.log(error);
    }
  });

export const feedbackTreeMapData = createAsyncThunk(
  "treeMap/feedbackTreeMapData",
  async (payload) => {
    try {
      let response = await axios.post(
        `${API_URL}/groundtruth_generation/treemap_feedback`,
        payload
      );
      return response.data;
    } catch (error) {
      console.log(error);
    }
  }
);

const treeMapSlice = createSlice({
  name: "treeMap",
  initialState: {
    data: null,
    feedbackData: [],
    loading: false,
    error: null,
  },
  reducers: {
    // optional reducers
  },
  extraReducers: (builder) => {
    builder
      .addCase(fetchTreeMapData.pending, (state) => {
        state.loading = true;
        state.error = null;
      })
      .addCase(fetchTreeMapData.fulfilled, (state, action) => {
        state.loading = false;
        state.data = action.payload;
      })
      .addCase(fetchTreeMapData.rejected, (state, action) => {
        state.loading = false;
        state.error = action.error.message;
      })
      .addCase(feedbackTreeMapData.pending, (state) => {
        state.loading = true;
        state.error = null;
      })
      .addCase(feedbackTreeMapData.fulfilled, (state, action) => {
        state.loading = false;
        state.feedbackData = action.payload;
      })
      .addCase(feedbackTreeMapData.rejected, (state, action) => {
        state.loading = false;
        state.error = action.error.message;
      });
  },
});

export default treeMapSlice.reducer;
