# React + Vite

#  Start Application
 ```bash
# Install dependencies
    npm install

# Run the app
    npm run dev



#  Evaluation & Data Collection Studio

This project is a web-based platform designed to manage evaluation suites, collect document data for training or assessment, and perform automated evaluations on target systems. It includes three primary modules:
1. **Data Store**
2. **Ground Truth**
3. **Eval Studio**
3. **Report**

## 📦 Features

### 🔹 Data Store
- Manage multiple **document collections**.
- Upload files via drag-and-drop to create a new collection.
- Edit existing collections to manage their file contents.
- Support for file formats like `.txt`, `.pdf`, `.csv`, etc.
- Collections can be used for tasks like "Detect Bias" or "Measure Accuracy".

### 🔹 Ground Truth
- Load and annotate documents with metrics like **Quality**, **Coverage**, or **Grammatical Accuracy**.
- Filter data by question set, topics, and metrics.
- Use **Bulk Upload** to mass import evaluation content.
- Export annotations for external analysis.
- Tree map visualization for progress and results.

### 🔹 Eval Studio
- Create and schedule **Evaluation Suites** for different target systems.
- Configure recurrence (daily, weekly, custom).
- Select target systems and evaluation question sets.
- Visualize and monitor evaluation results.
- Supports multiple evaluation types like Product Evaluation, Model Evaluation, etc.


### 🔹 Report
- Visualize evaluation metrics across different dimensions:
  - **Report By**: Innovation Suites, Target Systems, True Suite, etc.
  - **Metrics**: Accuracy, Bias, Toxicity

- View evaluation insights including:
  - **Total Runs**
  - **Average Accuracy, Bias, Toxicity**
  - **Evaluation Trends** (line chart over time)
  - **Evaluation Comparison** (bar chart by metric per run)
  - **Treemap Visualization** filtered by selected metric
- Export the report as a downloadable summary for presentations or audits.



## 🎨 Design References

- 🔹 [Report Screen (Eraser Mockup)](https://app.eraser.io/workspace/XnyYbz44U0BtRgspR99u)
- 🔹 [Report Slide (Google Slides)](https://docs.google.com/presentation/d/1LLbR0kSJ5E1xvtKJrFl6m_o36nzGd8JiWgh7xUVIL3M/edit?slide=id.g34a54b1a5d0_0_4#slide=id.g34a54b1a5d0_0_4)
